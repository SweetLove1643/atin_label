"""Delete agy conversations by id (files and list entries). Usage: python dev/agy/clean.py [--yes] <conversation-id>...

Only pass ids proven to come from run.py: recorded in dev/agy/state, or whose prompt names a file of dev/agy/tasks.
"""
import re
import shutil
import sqlite3
import sys
from pathlib import Path

HOME = Path.home() / ".gemini/antigravity-cli"
ids = [a for a in sys.argv[1:] if a != "--yes"]
if not ids or not all(re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", i) for i in ids):
    sys.exit("give full conversation ids")
paths = [
    p
    for i in ids
    for folder in ("annotations", "brain", "conversations", "implicit", "presence")
    for p in (HOME / folder).glob(i + "*")
]
print(len(ids), "conversations,", len(paths), "files and folders")
if "--yes" not in sys.argv:
    sys.exit("nothing deleted, add --yes")
for p in paths:
    shutil.rmtree(p) if p.is_dir() else p.unlink()
db = sqlite3.connect(HOME / "conversation_summaries.db", timeout=20)
with db:
    for table in ("conversation_summaries", "conversations_fts", "conversation_parents"):
        db.executemany(f"DELETE FROM {table} WHERE conversation_id = ?", [(i,) for i in ids])
print("list:", db.execute("PRAGMA integrity_check").fetchone()[0],
      db.execute("SELECT count(*) FROM conversation_summaries").fetchone()[0], "left")
