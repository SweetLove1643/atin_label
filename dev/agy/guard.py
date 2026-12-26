"""agy PreToolUse hook: keep agy inside this repository.

Allows known development commands, denies anything that leaves the repository or
that only the orchestrator may do (commit, push, ssh). This is a guard rail against
mistakes, not a security sandbox: code run through python or yarn is not inspected.
"""

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "dev" / "agy" / "state" / "guard.log"
PROTECTED = (".git", ".agents", "dev/agy/guard.py", "dev/agy/run.py", "dev/agy/state")

DENIED = [
    (r"\b(ssh|scp|sftp|rsync|plink|putty)\b", "no remote access"),
    (r"\bgit(?:\.exe)?\s+(?:-[Cc]\s+\S+\s+|-\S+\s+)*(commit|push|reset|clean|rebase|merge|checkout|switch|restore|tag|remote|config|stash|gc|filter-branch|update-ref)\b",
     "the orchestrator owns git state; only read commands, add, mv and rm are allowed"),
    (r"\bdocker\b.*\b(prune|rmi|volume\s+rm|system)\b", "no docker cleanup"),
    (r"\bdown\b.*(\s-v\b|--volumes)", "no volume removal"),
    (r"(^|[\s\"'/\\])\.env(\s|$|[\"'])", "no access to .env"),
    (r"~[/\\]|\$HOME|\$\{HOME|%USERPROFILE%|%APPDATA%|\$env:(USERPROFILE|APPDATA|LOCALAPPDATA|HOME)", "stay in the repository"),
    (r"(^|[;|&]\s*)bash\b", "use PowerShell or Python"),
    (r"\b(shutdown|reg|schtasks|winget|choco|Invoke-Expression|iex|Start-Process|setx|taskkill|Stop-Process)\b", "no system changes"),
    (r"-EncodedCommand", "no encoded commands"),
]
ALLOWED = set(
    "git python python3 py pytest pip node npm npx yarn corepack docker rg grep findstr ls dir cat type head tail wc sort uniq "
    "echo printf cd pwd mkdir cp mv rm sed awk find tree diff touch test true cut tr xargs black isort ruff tsc eslint opa "
    "get-childitem gci get-content gc select-string test-path new-item copy-item move-item remove-item set-content add-content "
    "out-file set-location get-location measure-object select-object where-object foreach-object sort-object write-output "
    "write-host resolve-path compare-object get-filehash out-string format-table format-list get-command".split()
)


def inside(value, cwd):
    value = value.removeprefix("file:///")
    value = re.sub(r"^/([a-zA-Z])/", r"\1:/", value)
    path = Path(value)
    path = Path(os.path.normpath(path if path.is_absolute() else Path(cwd) / path))
    return path == ROOT or ROOT in path.parents, path


def check_command(command, cwd):
    if cwd and not inside(cwd, ROOT)[0]:
        return "deny", "working directory is outside the repository"
    for pattern, reason in DENIED:
        if re.search(pattern, command, re.I):
            return "deny", reason
    for match in re.finditer(r"(?<![\w:])([a-zA-Z]:[\\/][^\s\"'|;&<>,]*|/[a-zA-Z]/[^\s\"'|;&<>,]*)", command):
        if not inside(match[1], cwd or ROOT)[0]:
            return "deny", f"path outside the repository: {match[1]}"
    for match in re.finditer(r"(?<![\w.])\.\.(?:[\\/][^\s\"'|;&<>,]*)?", command):
        if not inside(match[0], cwd or ROOT)[0]:
            return "deny", f"path outside the repository: {match[0]}"
    unquoted = re.sub(r"\"[^\"]*\"|'[^']*'", "Q", command)
    for part in re.split(r"&&|\|\||[;|\n&]", unquoted):
        words = [w for w in part.split() if not re.fullmatch(r"\w+=\S*|\$\w+", w) and w not in ("=", "(", ")", "{", "}")]
        if not words:
            continue
        name = re.split(r"[\\/]", words[0].strip("({"))[-1].lower().removesuffix(".exe").removesuffix(".cmd")
        if name not in ALLOWED and not name.startswith("$"):
            return "deny", f"command not in the allowed list: {name}"
    return "allow", ""


def check(data):
    call = data.get("toolCall") or {}
    name, args = call.get("name", ""), call.get("args") or {}
    cwd = data.get("cwd") or str(ROOT)
    command = args.get("CommandLine") or args.get("command")
    if command:
        return check_command(str(command), args.get("Cwd") or args.get("cwd") or cwd)

    artifacts = data.get("artifactDirectoryPath")
    readonly = bool(re.match(r"(view|read|list|grep|find|search|code)", name))
    for key, value in args.items():
        if not isinstance(value, str) or not re.search(r"(path|file|dir|uri|cwd)", key, re.I):
            continue
        if len(value) > 500 or "\n" in value or re.match(r"https?:", value):
            continue
        ok, path = inside(value, cwd)
        if not ok:
            home = Path.home() / ".gemini"
            if artifacts and Path(os.path.normpath(artifacts)) in [path, *path.parents]:
                continue
            if readonly and (home / "antigravity-cli" / "builtin") in path.parents:
                continue
            return "deny", f"path outside the repository: {path}"
        relative = path.relative_to(ROOT).as_posix()
        if path.name == ".env":
            return "deny", "no access to .env"
        # agy's own permission layer refuses this and ends the headless run, so refuse it here first.
        if relative == ".git" or relative.startswith(".git/"):
            return "deny", "use git commands instead of reading .git; continue without it"
        if not readonly and any(relative == p or relative.startswith(p + "/") for p in PROTECTED):
            return "deny", f"protected path: {relative}"
    return "allow", ""


def main():
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    try:
        data = json.loads(raw)
        decision, reason = check(data)
    except Exception as exc:  # fail closed
        data, decision, reason = {}, "deny", f"guard error: {exc!r}"
    call = data.get("toolCall") or {}
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            args = json.dumps(call.get("args"), ensure_ascii=False)[:400]
            f.write(f"{datetime.now():%F %T} {decision} {call.get('name')} {args} {reason}\n")
    except OSError:
        pass
    print(json.dumps({"decision": decision, "reason": reason}))


if __name__ == "__main__":
    main()
