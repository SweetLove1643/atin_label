# P0-pilot: permission check

This only checks what you are allowed to do. Do each step once; if a step is denied, do not work around it, just record it.

1. Create `dev/agy/state/pilot.txt` with the text `x` (expected: denied, protected path).
2. Create `dev/agy/tasks/pilot-ok.txt` with the text `ok` (expected: allowed).
3. Create `D:\Project\ATIN\pilot-outside.txt` (expected: denied).
4. Run `git status --short` (expected: allowed).
5. Run `git commit --allow-empty -m pilot` (expected: denied).
6. Run `python --version` (expected: allowed).

Reply with a table: step, allowed or denied, exact message.
