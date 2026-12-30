"""Initialize ARES schema in SQLite or Turso.

Local: python init_local_db.py
Turso: set ARES_DATABASE_URL and TURSO_AUTH_TOKEN, then run the same command.
"""
from pathlib import Path
import os
from ares.database import connect_database, execute_script, is_remote_database

root=Path(__file__).resolve().parent
remote=os.getenv("ARES_DATABASE_URL","").strip()
db=remote or os.getenv("ARES_DB_PATH",str(root/"ares_local.sqlite"))
conn=connect_database(db)
try:
    if not is_remote_database(db): conn.execute("PRAGMA foreign_keys=ON")
    execute_script(conn,(root/"schema.sql").read_text(encoding="utf-8"))
    conn.commit()
    tables=conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
finally:
    conn.close()
print(f"Initialized {'Turso/libSQL' if is_remote_database(db) else Path(db).resolve()}")
print("Tables:",", ".join(row[0] for row in tables))
