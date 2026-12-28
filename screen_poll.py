"""Read-only vendor status collector. No screen command endpoints."""


import json
import os
from pathlib import Path
import re
import sqlite3
import time
from datetime import datetime, UTC, timedelta


ROOT = Path("/var/lib/parkbeam-screen-status")
DB = ROOT/"status.sqlite"
from core.example_policy import SYNC_FRESH
POLL_INTERVAL_SECONDS = 5 * 60
RENEW = 90 * 60
LIFETIME = 120 * 60
BACKOFF = (30,60,120,300)
LOCK_DELAY = 900


class Rejected(ValueError):
    def __init__(self,reason,stage="batch",total=None,online=None,detail=None):
        super().__init__(reason)
        self.reason=reason
        self.stage=stage
        self.total=total
        self.online=online
        self.detail=detail or {}


def validate(ids,stage):
    if not isinstance(ids,(list,set,frozenset)) or len(ids)>1000 or not all(
            isinstance(i,str) and re.fullmatch("[0-9]{1,20}",i) for i in ids):
        raise Rejected("format",stage)
    if len(set(ids))!=len(ids):
        raise Rejected("duplicate",stage)


def check_sets(devices,online):
    validate(devices,"all")
    validate(online,"online")
    if not devices or not online or not set(online)<=set(devices):
        reason="empty_all" if not devices else "empty_online" if not online else "subset"
        raise Rejected(reason,"batch",len(devices),len(online))


def init(db,reference=None):
    first=not db.execute("SELECT 1 FROM sqlite_master WHERE name='trusted'").fetchone()
    db.executescript("""
      BEGIN IMMEDIATE;
      CREATE TABLE IF NOT EXISTS poll_health(id INTEGER PRIMARY KEY,info TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS poll_notes(seq INTEGER PRIMARY KEY,mode TEXT,reason TEXT,action TEXT);
      CREATE TABLE IF NOT EXISTS trusted(id INTEGER PRIMARY KEY,at TEXT,states TEXT);
      CREATE TABLE IF NOT EXISTS alert(id INTEGER PRIMARY KEY,first TEXT,attempt TEXT,auto INTEGER,
          reason TEXT,stage TEXT,incident INTEGER);
      CREATE TABLE IF NOT EXISTS incidents(seq INTEGER PRIMARY KEY,first TEXT,last TEXT,
          reason TEXT,stage TEXT,total INTEGER,online INTEGER,detail TEXT,times INTEGER,recovered TEXT);
      CREATE TABLE IF NOT EXISTS status(id TEXT PRIMARY KEY,online INTEGER);
      CREATE TABLE IF NOT EXISTS outages(seq INTEGER PRIMARY KEY,screen TEXT,started TEXT,ended TEXT);
      CREATE UNIQUE INDEX IF NOT EXISTS one_open ON outages(screen) WHERE ended IS NULL;
      CREATE TABLE IF NOT EXISTS sync(id INTEGER PRIMARY KEY,success TEXT,failed TEXT);
      INSERT OR IGNORE INTO sync(id) VALUES(1);
      CREATE TABLE IF NOT EXISTS sync_history(
        seq INTEGER PRIMARY KEY, finished TEXT NOT NULL, manual INTEGER NOT NULL,
        ok INTEGER NOT NULL, total INTEGER, online INTEGER);
    """)


    with db:
        if "gap" not in {r[1] for r in db.execute("PRAGMA table_info(outages)")}:
            db.execute("ALTER TABLE outages ADD COLUMN gap INTEGER DEFAULT 0")
        if not first:
            return
        if reference is None:
            reference=[r["id"] for r in json.loads(Path(__file__).with_name("screen_snapshot.json").read_text("utf8"))]
        validate(reference,"reference")
        states=dict(db.execute("SELECT id,online FROM status"))
        success=db.execute("SELECT success FROM sync WHERE id=1").fetchone()[0]
        evidence=db.execute("SELECT finished,total,online FROM sync_history WHERE ok=1 ORDER BY seq DESC LIMIT 1").fetchone()
        opened={r[0] for r in db.execute("SELECT screen FROM outages WHERE ended IS NULL")}
        if (success and states and set(reference)==states.keys() and set(states.values())<={0,1}
                and sum(states.values()) and evidence==(success,len(states),sum(states.values()))
                and opened=={k for k,v in states.items() if not v}):
            db.execute("INSERT INTO trusted VALUES(1,?,?)",(success,json.dumps(states)))


def assess(db,result):
    if isinstance(result,Rejected):
        raise result
    if result is None:
        raise Rejected("network")
    devices,online=result
    check_sets(devices,online)
    devices,online=set(devices),set(online)
    def reject(reason,**info):
        raise Rejected(reason,"review",len(devices),len(online),info)
    baseline=db.execute("SELECT at,states FROM trusted WHERE id=1").fetchone()
    if not baseline:
        reject("unverified")
    states=json.loads(baseline[1])
    if states!=dict(db.execute("SELECT id,online FROM status")) or baseline[0]!=db.execute("SELECT success FROM sync").fetchone()[0]:
        reject("inconsistent")
    if {k for k,v in states.items() if not v}!={r[0] for r in db.execute("SELECT screen FROM outages WHERE ended IS NULL")}:
        reject("inconsistent")
    if devices!=states.keys():
        added=devices-states.keys()
        lost=states.keys()-devices
        reject("inventory",added=len(added),lost=len(lost),examples=sorted(added|lost)[:5])
    before={k for k,v in states.items() if v}
    drop=len(before)-len(online)
    flips=len(before^online)
    if (drop>=5 and drop*2>=len(before)) or (flips>=5 and flips*2>=len(devices)):
        reject("jump",drop=drop,flips=flips,examples=sorted(before^online)[:5])
    return devices,online


def failure(db,exc,at,manual):
    detail=json.dumps(exc.detail,sort_keys=True)
    if len(detail.encode())>1024:
        detail="{}"
    row=db.execute("SELECT incident FROM alert").fetchone()
    same=row and db.execute("""UPDATE incidents SET last=?,times=times+1,total=?,online=?
        WHERE seq=? AND reason=? AND stage=? AND detail=? AND recovered IS NULL""",
        (at,exc.total,exc.online,row[0],exc.reason,exc.stage,detail)).rowcount
    if same:
        seq=row[0]
    else:
        seq=db.execute("""INSERT INTO incidents(first,last,reason,stage,total,online,detail,times)
            VALUES(?,?,?,?,?,?,?,1)""",(at,at,exc.reason,exc.stage,exc.total,exc.online,detail)).lastrowid
    db.execute("""INSERT INTO alert VALUES(1,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
        attempt=excluded.attempt,auto=auto+excluded.auto,reason=excluded.reason,
        stage=excluded.stage,incident=excluded.incident""",(at,at,int(not manual),exc.reason,exc.stage,seq))
    db.execute("UPDATE sync SET failed=?",(at,))


def record(db,result,at,manual=False,cycle=None):
    from datetime import timedelta
    with db:
        db.execute("BEGIN IMMEDIATE")
        latest=db.execute("SELECT success FROM sync WHERE id=1").fetchone()[0]
        if latest and datetime.fromisoformat(at)<datetime.fromisoformat(latest):
            result=Rejected("clock")
        try:
            devices,online=assess(db,result)
        except Rejected as exc:
            reason=exc.reason
            failure(db,exc,at,manual)
            counts=(exc.total,exc.online)
            ok=False
        else:
            counts=(len(devices),len(online))
            ok=True
            success,failed=db.execute("SELECT success,failed FROM sync").fetchone()
            if failed or (datetime.fromisoformat(at)-datetime.fromisoformat(success)).total_seconds()>SYNC_FRESH:
                db.execute("UPDATE outages SET gap=1 WHERE ended IS NULL")
            for key in devices:
                connected=key in online
                db.execute("UPDATE status SET online=? WHERE id=?",(connected,key))
                if connected:
                    db.execute("UPDATE outages SET ended=? WHERE screen=? AND ended IS NULL",(at,key))
                else:
                    db.execute("INSERT OR IGNORE INTO outages(screen,started) VALUES(?,?)",(key,at))
            db.execute("UPDATE sync SET success=?,failed=NULL",(at,))
            db.execute("UPDATE trusted SET at=?,states=?",(at,json.dumps({k:int(k in online) for k in devices})))
            db.execute("UPDATE incidents SET recovered=? WHERE recovered IS NULL",(at,))
            db.execute("DELETE FROM alert")
        db.execute("INSERT INTO sync_history(finished,manual,ok,total,online) VALUES(?,?,?,?,?)",
                   (at,manual,ok,*counts))
        db.execute("DELETE FROM sync_history WHERE seq NOT IN (SELECT seq FROM sync_history ORDER BY seq DESC LIMIT 10)")
        if cycle:
            seq=db.execute("SELECT max(seq) FROM sync_history").fetchone()[0]
            health=cycle.finish(ok,at)
            if ok and failed:
                cycle.recovered=health["recovered"]=at
            db.execute("INSERT OR REPLACE INTO poll_health VALUES(1,?)",(json.dumps(health),))
            db.execute("INSERT OR REPLACE INTO poll_notes VALUES(?,?,?,?)",
                       (seq,cycle.mode,None if ok else reason,cycle.action))
            db.execute("DELETE FROM poll_notes WHERE seq NOT IN (SELECT seq FROM sync_history)")
        cutoff=(datetime.fromisoformat(at)-timedelta(days=30)).isoformat()
        db.execute("""DELETE FROM incidents WHERE last<? OR seq NOT IN
            (SELECT seq FROM incidents ORDER BY last DESC,seq DESC LIMIT 100)""",(cutoff,))
        return ok


