"""Run one agy task to completion, surviving quota limits.

    python dev/agy/run.py <task-id>              # prompt: dev/agy/tasks/<task-id>.md
    python dev/agy/run.py <task-id> --feedback f # send review feedback to the same conversation

Exit codes: 0 finished (still needs review), 2 failed, 75 every quota is empty for a long time.
"""

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "dev" / "agy" / "state"
AGY = shutil.which("agy") or str(Path(os.environ["LOCALAPPDATA"]) / "agy" / "bin" / "agy.exe")
# Quota group prefix -> model. None keeps the user's default: Orchestrator (Neon + Hydrogen).
MODELS = [("gemini", None), ("3p", "claude-opus-5-5-high")]
MIN_FRACTION = 0.02
MAX_WAIT = 12 * 3600

RULES = (
    "Work only inside this repository. Do not commit. Do not touch files outside the task scope. "
    "Run the acceptance commands and report their real output, including failures. "
    "How to run tests: dev/agy/TESTING.md. "
    "If the task contradicts the code, stop and explain."
)


def say(text):
    print(f"[{datetime.now():%H:%M:%S}] {text}", flush=True)


def agy(args, log=None):
    proc = subprocess.run([AGY, *args], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True)
    out, err = proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")
    if log:
        log.write_text(f"$ {args}\n--- stdout\n{out}\n--- stderr\n{err}\n", encoding="utf-8")
    for line in reversed(out.strip().splitlines() or [""]):
        try:
            data = json.loads(line)
            if isinstance(data, dict):
                return proc.returncode, data, err
        except ValueError:
            pass
    try:
        return proc.returncode, json.loads(out), err
    except ValueError:
        return proc.returncode, {}, out + err


def quota():
    """Return {group: (remaining fraction, seconds until the empty bucket resets)}."""
    _, data, _ = agy(["usage", "--json"])
    result = {}
    for group in data["command"]["data"]["groups"]:
        for bucket in group["buckets"]:
            name = bucket["id"].rsplit("-", 1)[0]
            left = bucket.get("remaining_fraction", 0)
            wait = 0
            if left < MIN_FRACTION and bucket.get("reset_time"):
                reset = datetime.fromisoformat(bucket["reset_time"].replace("Z", "+00:00"))
                wait = max(0, (reset - datetime.now(timezone.utc)).total_seconds())
            old = result.get(name, (1, 0))
            result[name] = (min(old[0], left), max(old[1], wait))
    return result


def pick_model(prefer=None):
    """Return a model with quota left, waiting for the nearest reset when there is none."""
    models = sorted(MODELS, key=lambda item: item[0] != prefer)
    while True:
        left = quota()
        say("quota " + ", ".join(f"{k} {v[0]:.0%}" for k, v in left.items()))
        for prefix, model in models:
            if left.get(prefix, (0, 0))[0] >= MIN_FRACTION:
                return prefix, model
        wait = min(v[1] for v in left.values()) + 120
        if wait > MAX_WAIT:
            say(f"all quota empty for {wait / 3600:.1f}h")
            sys.exit(75)
        say(f"all quota empty, sleeping {wait / 60:.0f} min")
        time.sleep(wait)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task")
    parser.add_argument("--feedback", help="file with review feedback, relative to the repository")
    parser.add_argument("--fresh", action="store_true", help="ignore the saved conversation")
    parser.add_argument("--group", choices=[m[0] for m in MODELS], help="quota group to use first")
    opts = parser.parse_args()

    if os.name == "nt":  # keep the machine awake while this process lives
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)

    STATE.mkdir(parents=True, exist_ok=True)
    state_file = STATE / f"{opts.task}.json"
    state = json.loads(state_file.read_text("utf-8")) if state_file.exists() and not opts.fresh else {}

    def save(**values):
        state.update(values, updated=datetime.now().isoformat(timespec="seconds"))
        state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    task_file = f"dev/agy/tasks/{opts.task}.md"
    if opts.feedback:
        prompt = f"Review feedback on your work is in {opts.feedback}. Read it and fix every point. {RULES}"
    elif state.get("conversation"):
        prompt = f"You were interrupted. Check `git status` and `git diff`, then finish {task_file}. {RULES}"
    else:
        prompt = f"Read {task_file} and complete that task. {RULES}"

    failures = 0
    while True:
        group, model = pick_model(opts.group or state.get("group"))
        args = ["-p", prompt, "--output-format", "json", "--mode", "auto"]
        if model:
            args += ["--model", model]
        if state.get("conversation"):
            args += ["--conversation", state["conversation"]]
        turn = state.get("turns", 0) + 1
        save(status="running", turns=turn, group=group)
        say(f"{opts.task} turn {turn} on {model or 'default orchestrator'}")
        started = time.time()
        code, data, err = agy(args, STATE / f"{opts.task}.{turn}.log")
        if data.get("conversation_id"):
            save(conversation=data["conversation_id"])
        say(f"exit {code}, status {data.get('status')}, {(time.time() - started) / 60:.1f} min")

        # A tool that agy refuses in headless mode ends the run with "SUCCESS" and an empty response.
        denied = [d.get("display_name") for d in data.get("denied_actions") or []]
        if code == 0 and data.get("status") == "SUCCESS" and (data.get("response") or "").strip():
            if denied:
                say(f"note: agy refused {denied}")
            save(status="needs-review")
            print(data.get("response", "")[-5000:])
            return 0

        prompt = f"You were interrupted. Check `git status` and `git diff`, then finish {task_file}. {RULES}"
        if denied:
            prompt += f" A tool call was refused ({denied}); do not repeat it, find another way or skip it."
        if quota().get(group, (0, 0))[0] < MIN_FRACTION:
            save(status="quota")
            continue
        failures += 1
        say(f"failure {failures}: {(data.get('error') or data.get('response') or err)!s:.600}")
        if failures > 2:
            save(status="failed")
            return 2
        time.sleep(30)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
