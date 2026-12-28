"""Bounded error ledger. Never opens a parking database."""
import json
import os
import sqlite3
from pathlib import Path

ROOT = Path("/var/lib/parkbeam-errors")


def open_store(root):
    live = root / "recent.sqlite"
    backup = root / "backup.sqlite"
    db = sqlite3.connect(live,timeout=2)
    try:
        db.execute("PRAGMA secure_delete=ON")
        db.execute("ATTACH DATABASE ? AS batch",(str(backup),))
        for schema in ("main","batch"):
            db.execute(f"PRAGMA {schema}.journal_mode=DELETE")
            db.execute(f"PRAGMA {schema}.synchronous=FULL")
            db.execute(f"""CREATE TABLE IF NOT EXISTS {schema}.errors(
                seq INTEGER PRIMARY KEY, received TEXT, lot TEXT, code TEXT,
                status INTEGER, reason TEXT, body TEXT)""")
        if os.name=="posix":
            live.chmod(0o640)
            backup.chmod(0o600)
        return db
    except Exception:
        db.close()
        raise


def append(db, record):
    with db:
        seq = db.execute("""INSERT INTO main.errors(received,lot,code,status,reason,body)
            VALUES(?,?,?,?,?,?)""",(record["received"],record["lot"],record["code"],
                record["status"],record["reason"],json.dumps(record["body"]))).lastrowid
        db.execute("DELETE FROM main.errors WHERE seq<=?",(seq-100,))
        # Both databases use rollback journals. Commit the rollover as one transaction.
        if seq%100==0:
            db.execute("DELETE FROM batch.errors")
            db.execute("INSERT INTO batch.errors SELECT * FROM main.errors ORDER BY seq")
        return seq
