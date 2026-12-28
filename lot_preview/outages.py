"""Independent local outage observations. Never merge demo runs with vendor data."""
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

from fastapi import HTTPException
from pydantic import BaseModel, StrictBool


class Observation(BaseModel):
    online: StrictBool


def observe(db, key, online, at):
    if online is None:
        return
    if online:
        db.execute("""UPDATE outages SET ended=? WHERE screen=? AND ended IS NULL
                      AND started<=?""", (at,key,at))
    else:
        db.execute("INSERT OR IGNORE INTO outages(screen,started) VALUES(?,?)", (key,at))


def install_history(app, catalogue, private, on_reconnect=None):
    with closing(sqlite3.connect(catalogue.path)) as db:
        db.executescript("""
            CREATE TABLE outages(seq INTEGER PRIMARY KEY,screen TEXT,started TEXT,ended TEXT);
            CREATE UNIQUE INDEX open_event ON outages(screen) WHERE ended IS NULL;
        """)

    @app.get("/demo/outages/{key}", dependencies=private)
    def history(key:str):
        with closing(sqlite3.connect(catalogue.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT started,ended FROM outages WHERE screen=? ORDER BY seq DESC",(key,))
            return dict(rows=[dict(r) for r in rows],now=datetime.now(UTC).isoformat())

    @app.post("/demo/outages/{key}", dependencies=private)
    def simulate(key:str, item:Observation):
        with catalogue.lock, closing(sqlite3.connect(catalogue.path)) as db, db:
            if not db.execute("SELECT 1 FROM screens WHERE id=? AND deleted=0",(key,)).fetchone():
                raise HTTPException(404)
            observe(db,key,item.online,datetime.now(UTC).isoformat())
            db.commit()
            if item.online and on_reconnect:
                on_reconnect(key)
            return {"ok":True}
