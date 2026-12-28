"""Read-only integrity checks. Return aggregate counts, never business payloads."""
from contextlib import closing
from datetime import UTC,datetime
import json
import sqlite3


def read(path):
    return closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.4))


def inspect(files):
    result={}
    with read(files["config"]) as c:
        c.execute("BEGIN")
        version=c.execute("SELECT version FROM config_revision").fetchone()
        screens=dict(c.execute("SELECT id,deleted FROM screens"))
        active={k for k,v in screens.items() if not v}
        lives=dict(c.execute("SELECT screen,life FROM publication_reactivation"))
        result["binding"]=c.execute("""SELECT count(*) FROM bindings b
            LEFT JOIN lots l ON l.id=b.lot LEFT JOIN screens s ON s.id=b.screen
            LEFT JOIN publication_generation g ON g.screen=b.screen
            WHERE l.id IS NULL OR s.id IS NULL OR s.deleted!=0 OR coalesce(g.gen,0)<1""").fetchone()[0]
    with read(files["status"]) as db:
        db.execute("BEGIN")
        states=dict(db.execute("SELECT id,online FROM status"))
        trusted=db.execute("SELECT states FROM trusted JOIN sync ON trusted.at=sync.success WHERE sync.id=1").fetchone()
        result["inventory"]=len(active.symmetric_difference(states))
        result["baseline"]=int(not trusted or json.loads(trusted[0])!=states)
        opened={k for k, in db.execute("SELECT screen FROM outages WHERE ended IS NULL")}
        result["outages"]=len(opened.symmetric_difference(k for k,v in states.items() if not v))
    with read(files["publication"]) as db:
        db.execute("BEGIN")
        profiles={k.removeprefix("SIM-"):json.loads(v) for k,v in db.execute("SELECT screen,data FROM profiles")}
        result["profile"]=len(profiles.keys()-screens.keys())
        result["lifecycle"]=sum(bool(p.get("sendEnabled") and p.get("sendLife")!=lives.get(k)) for k,p in profiles.items() if k in active)
        result["task"]=db.execute("""SELECT
            (SELECT count(*) FROM tasks t LEFT JOIN delivery d ON d.task=t.id
             WHERE d.task IS NULL OR t.screen IS NOT 'SIM-'||d.device)+
            (SELECT count(*) FROM delivery d LEFT JOIN tasks t ON t.id=d.task WHERE t.id IS NULL)+
            (SELECT count(*) FROM delivery_log l LEFT JOIN tasks t ON t.id=l.task
             WHERE l.task IS NOT NULL AND t.id IS NULL)""").fetchone()[0]
        actual={(k.removeprefix("SIM-"),i) for k,i in db.execute("SELECT screen,id FROM tasks WHERE finished IS NULL")}
        expected={(k,p["pending"]) for k,p in profiles.items() if p.get("pending")}
        result["pending"]=len(actual^expected)+sum(k not in active for k,i in actual)
    with read(files["config"]) as c:
        if version!=c.execute("SELECT version FROM config_revision").fetchone():
            raise RuntimeError("Configuration changed during inspection")
    return result


def report(files):
    try:
        counts=inspect(files)
    except (KeyError,TypeError,ValueError,RuntimeError,sqlite3.Error,OSError):
        counts=None
    return dict(at=datetime.now(UTC).isoformat(),counts=counts)
