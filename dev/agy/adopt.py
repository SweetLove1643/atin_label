"""Wait for a surviving agy process, then resume its task to collect the report.

    python dev/agy/adopt.py <pid> <task-id>
"""

import subprocess
import sys
import time

pid, task = sys.argv[1:3]
while True:
    found = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FI", "IMAGENAME eq agy.exe", "/NH"],
                           capture_output=True, text=True).stdout
    if pid not in found:
        break
    time.sleep(10)
print(f"agy {pid} ended, resuming {task}", flush=True)
sys.exit(subprocess.run([sys.executable, "dev/agy/run.py", task], cwd=f"dev/agy/worktrees/{task}").returncode)
