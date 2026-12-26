import pytest
from guard import ROOT, check

R = str(ROOT)
OUT = str(ROOT.parent)


def decide(name, **args):
    return check({"toolCall": {"name": name, "args": args}, "cwd": R})[0]


@pytest.mark.parametrize("command", [
    "git status --short", "git diff HEAD~1 -- docs", "git log a..b", "git -C model-hub status",
    "cd model-hub; python -m pytest -q | Select-Object -Last 5", f"ls {R}\\docs",
    "cat model-hub/.env.example", "docker compose -p atinlabel_dev up -d",
])
def test_allowed(command):
    assert decide("run_command", CommandLine=command) == "allow"


@pytest.mark.parametrize("command", [
    "git push", "git -C . push", "git -c a=b commit -m x", "git --no-pager reset --hard", "git.exe push",
    "ssh server183 ls", f"Remove-Item {OUT}\\x", "cat ../../secret", "type .env", "powershell -c ls",
    "docker compose -p atinlabel_dev down -v", "docker system prune", "cat ~/.ssh/config",
    "ls; curl http://example.com",
])
def test_denied(command):
    assert decide("run_command", CommandLine=command) == "deny"


@pytest.mark.parametrize("path,expected", [
    (f"{R}\\docs\\x.md", "allow"), ("docs/x.md", "allow"), (f"{OUT}\\x.md", "deny"),
    (".agents/hooks.json", "deny"), ("dev/agy/guard.py", "deny"), (".env", "deny"),
])
def test_write(path, expected):
    assert decide("write_to_file", TargetFile=path) == expected


def test_read_outside():
    assert decide("view_file", AbsolutePath="C:\\Users\\someone\\.ssh\\config") == "deny"


def test_read_git_dir():
    assert decide("read_file", Path=f"{R}\\.git") == "deny"
    assert decide("read_file", Path=f"{R}\\.gitignore") == "allow"
