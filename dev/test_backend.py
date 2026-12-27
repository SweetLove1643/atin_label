"""Run backend tests of a source tree, each target in its own container, in parallel.

    python dev/test_backend.py [--tree DIR] [--jobs 3] cvat.apps.lambda_manager cvat.apps.iam
    python dev/test_backend.py --rules          # generate and run the OPA permission tests
    python dev/test_backend.py app.tests.A,app.tests.B   # comma: same container
    python dev/test_backend.py --migrations     # manage.py check and makemigrations --check
    python dev/test_backend.py --postgres app.tests   # raw SQL: a throwaway database in the running dev PostgreSQL

At most 3 containers run at once on this computer, others wait for a slot.
Each container has an in-memory SQLite database and private redis and OPA servers, so targets do
not affect each other or the dev environment. Needs the atinlabel/server:test image (dev/test.Dockerfile).
"""

import argparse
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RULES = (
    "cp -r /opt/cvat/cvat/apps /tmp/apps; cd /tmp; python apps/iam/rules/tests/generate_tests.py -a apps >/dev/null"
    " && opa test --timeout 60s $(ls -d apps/*/rules)"
)
MIGRATIONS = "python manage.py check && python manage.py makemigrations --check --dry-run"


# Containers of all checkouts together. The name is the lock: creating a second one with it fails.
SLOTS = 3


def docker(tree, args, entrypoint=None, postgres=False):
    command = ["docker", "run", "--rm", "-m", "1500m", "--cpus", "2", "--add-host", "opa:127.0.0.1", "-w", "/opt/cvat"]
    command += ["-v", f"{tree / 'cvat'}:/opt/cvat/cvat:ro", "-v", f"{tree / 'manage.py'}:/opt/cvat/manage.py:ro"]
    if postgres:
        command += ["--network", "atinlabel_dev_atinlabel"]
    settings = "testing_postgres" if postgres else "testing"
    for value in (f"DJANGO_SETTINGS_MODULE=cvat.settings.{settings}", "PYTHONDONTWRITEBYTECODE=1",
                  "CVAT_REDIS_INMEM_PASSWORD=", "CVAT_BASE_DIR=/home/django"):
        command += ["-e", value]
    if entrypoint:
        command += ["--entrypoint", entrypoint]
    while True:
        for slot in range(SLOTS):
            named = [*command[:3], "--name", f"atinlabel_test_{slot}", *command[3:]]
            proc = subprocess.run([*named, "atinlabel/server:test", *args], capture_output=True)
            if not (proc.returncode == 125 and b"is already in use" in proc.stderr):
                break
        else:
            time.sleep(5)
            continue
        break
    return proc.returncode, (proc.stdout + proc.stderr).decode("utf-8", "replace")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("targets", nargs="*")
    parser.add_argument("--tree", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--rules", action="store_true")
    parser.add_argument("--migrations", action="store_true")
    parser.add_argument("--postgres", action="store_true")
    opts = parser.parse_args()
    tree = opts.tree.resolve()

    runs = [(target, target.split(","), None) for target in opts.targets]
    if opts.rules:
        runs.append(("rules", ["-c", RULES], "bash"))
    if opts.migrations:
        runs.append(("migrations", ["-c", MIGRATIONS], "bash"))
    if not runs:
        parser.error("nothing to run")

    failed = False
    with ThreadPoolExecutor(opts.jobs) as pool:
        results = pool.map(lambda run: (run[0], *docker(tree, run[1], run[2], opts.postgres)), runs)
        for name, code, output in results:
            summary = " ".join(re.findall(r"^(?:Ran .*|OK.*|FAILED.*|PASS: .*|FAIL: \d.*|No changes.*)$", output, re.M))
            print(f"{'ok  ' if code == 0 else 'FAIL'} {name}: {summary}", flush=True)
            if code:
                failed = True
                print(output[-6000:])
    return int(failed)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
