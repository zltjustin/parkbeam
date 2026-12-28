"""Read the latest committed authorization list without depending on the web process."""
import logging
import re
import sqlite3
import threading
from contextlib import closing
from pathlib import Path


class Authorizations:
    def __init__(self):
        self.lock = threading.Lock()
        self.previous = None
        self.failed = False

    def get(self, path):
        with self.lock:
            try:
                uri = Path(path).as_uri()+"?mode=ro"
                with closing(sqlite3.connect(uri,uri=True,timeout=.08)) as db:
                    db.execute("BEGIN")
                    if db.execute("PRAGMA user_version").fetchone()[0]!=1:
                        raise ValueError
                    rows = db.execute("SELECT id,enabled FROM lots").fetchall()
                    if not rows and not db.execute("SELECT 1 FROM removed LIMIT 1").fetchone():
                        raise ValueError
                    if any(not isinstance(k,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",k)
                           or enabled not in (0,1) for k,enabled in rows):
                        raise ValueError
                    self.previous = frozenset(k for k,enabled in rows if enabled)
                self.failed = False
            except (sqlite3.Error,ValueError,OSError):
                if not self.failed:
                    logging.getLogger("uvicorn.error").warning("Lot authorization unavailable; using last valid list if present")
                self.failed = True
            return self.previous


access = Authorizations()
