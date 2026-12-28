"""Versioned projection. The V1 source is always read-only."""
import json
import sqlite3
import subprocess
import time
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

SOURCE = Path("/var/lib/parkbeam-bridge/ingress/inbox.sqlite")
DEST = Path("/var/lib/parkbeam-admin/snapshot-v2.sqlite")
FIELDS = "rowid,id,lot,observed,body,received,outcome"
LATEST = """SELECT l.lot,l.observed,l.id FROM latest l CROSS JOIN production_events e
 WHERE e.id=l.id AND e.lot=l.lot AND e.observed=l.observed AND e.outcome='ACCEPTED'"""
BJ = timezone(timedelta(hours=8))
PREFIX = ("example_round_a_", "example_round_b_")
CONFIRMED = {PREFIX[0]+lot+"_"+suffix: lot for lot in ("A01","A02")
             for suffix in "initial zero closed unknown reopen final late".split()}

SCHEMA = """
CREATE TABLE events(seq INTEGER PRIMARY KEY,id TEXT UNIQUE,lot TEXT,
 observed TEXT,body TEXT,received TEXT,outcome TEXT);
CREATE VIEW production_events AS SELECT seq AS rowid,id,lot,observed,body,received,outcome FROM events;
CREATE INDEX by_time ON events(received,id);
CREATE INDEX by_age ON events(received);
CREATE INDEX by_lot ON events(lot,received,id);
CREATE INDEX by_result ON events(outcome,received,id);
CREATE TABLE archived_tests(rowid INTEGER PRIMARY KEY,id TEXT UNIQUE,lot TEXT,
 observed TEXT,body TEXT,received TEXT,outcome TEXT);
CREATE TABLE current_values(rowid INTEGER,id TEXT UNIQUE,lot TEXT PRIMARY KEY,
 observed TEXT,body TEXT,received TEXT,outcome TEXT,previous TEXT,prior_time TEXT);
CREATE VIEW latest AS SELECT lot,observed,id FROM current_values;
CREATE TABLE metadata(name TEXT PRIMARY KEY,value TEXT);
CREATE TABLE daily(day TEXT PRIMARY KEY,today INTEGER,stale INTEGER);
PRAGMA user_version=2;
"""


def verify_archive(key, lot):
    if key.startswith(PREFIX):
        if CONFIRMED.get(key) != lot:
            raise RuntimeError("Unconfirmed test identity; review before advancing")
        return True
    return False


def capture(src, dest, service, *, now=None, pause=.03, require_archive=False, rotate=False):
    if src.resolve()==dest.resolve() or dest.is_symlink() or (dest.exists() and src.samefile(dest)):
        raise ValueError("Source and destination must differ")
    with closing(sqlite3.connect(dest,timeout=.3)) as out, closing(
            sqlite3.connect(src.resolve().as_uri()+"?mode=ro",uri=True,timeout=.1)) as db, out:
        if not out.execute("SELECT 1 FROM sqlite_master").fetchone():
            out.executescript("BEGIN;"+SCHEMA+"COMMIT;")
        if out.execute("PRAGMA user_version").fetchone()[0]!=2:
            raise RuntimeError("Use a separate v2 snapshot")
        db.execute("PRAGMA query_only=ON")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='view' AND name='production_events'").fetchone():
            raise RuntimeError("Missing production view")
        out.execute("BEGIN IMMEDIATE")
        meta=dict(out.execute("SELECT * FROM metadata"))
        if meta and not {"tail","service","snapshot","last","retained"}<=meta.keys():
            raise RuntimeError("Incomplete projection metadata")
        tail=tuple(json.loads(meta.get("tail","[]")))
        retained=int(meta.get("retained",0))
        last=meta.get("last","")
        current={r[2]:r for r in out.execute("SELECT * FROM current_values")}
        if meta and not tail and (retained or current):
            raise RuntimeError("Missing watermark")
        dirty=set()
        days=Counter()
        late=Counter()
        before=dict((d,(n,s)) for d,n,s in out.execute("SELECT * FROM daily"))
        while True:
            stamp=now or datetime.now(UTC)
            with db:
                db.execute("BEGIN")
                if tail and db.execute("SELECT "+FIELDS+" FROM production_events WHERE rowid=?",
                                       (tail[0],)).fetchone()!=tail:
                    raise RuntimeError("Source watermark changed; rebuild separately")
                rows=db.execute("SELECT "+FIELDS+" FROM production_events WHERE rowid>? ORDER BY rowid LIMIT 250",
                                (tail[0] if tail else 0,)).fetchall()
                if len(rows)<250:
                    pointers=db.execute(LATEST).fetchall()
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='legacy_ids'").fetchone():
                        expected=db.execute("SELECT count(*) FROM latest WHERE id NOT IN (SELECT id FROM legacy_ids)").fetchone()[0]
                        if expected!=len(pointers):
                            raise RuntimeError("Invalid latest reference")
            batch=[]
            for row in rows:
                seq,key,lot,observed,body,received,result=row
                if verify_archive(key,lot):
                    out.execute("INSERT INTO archived_tests VALUES(?,?,?,?,?,?,?)",row)
                    continue
                day=datetime.fromisoformat(received).astimezone(BJ).date()
                days[day]+=1
                late[day]+=result=="STALE"
                last=max(last,received)
                batch.append(row)
                if result=="ACCEPTED":
                    prev=current.get(lot)
                    if prev and prev[3]>=observed:
                        raise RuntimeError("Non-increasing accepted value")
                    current[lot]=row+(prev[4] if prev else None,prev[3] if prev else None)
                    dirty.add(lot)
                elif result!="STALE":
                    raise RuntimeError("Invalid result")
            retained+=len(batch)
            out.executemany("INSERT INTO events VALUES(?,?,?,?,?,?,?)",batch)
            if rows:
                tail=rows[-1]
            if len(rows)<250:
                break
            if pause:
                time.sleep(pause)
        if require_archive and dict(out.execute("SELECT id,lot FROM archived_tests"))!=CONFIRMED:
            raise RuntimeError("Archive evidence mismatch")
        real={(lot,t,key) for lot,t,key in pointers if not verify_archive(key,lot)}
        if real!={(r[2],r[3],r[1]) for r in current.values()}:
            raise RuntimeError("Latest mismatch")
        out.executemany("INSERT OR REPLACE INTO current_values VALUES(?,?,?,?,?,?,?,?,?)",
                        (current[k] for k in dirty))
        cutoff=(stamp.astimezone(BJ).date()-timedelta(days=29)).isoformat()
        out.execute("DELETE FROM daily WHERE day<?",(cutoff,))
        for day,count in days.items():
            if day.isoformat()>=cutoff:
                out.execute("""INSERT INTO daily VALUES(?,?,?) ON CONFLICT(day) DO UPDATE
                  SET today=today+excluded.today,stale=stale+excluded.stale""",(day.isoformat(),count,late[day]))
        expected_days={d:v for d,v in before.items() if d>=cutoff}
        for day,count in days.items():
            d=day.isoformat()
            if d>=cutoff:
                n,s=expected_days.get(d,(0,0))
                expected_days[d]=(n+count,s+late[day])
        if (expected_days!={d:(n,s) for d,n,s in out.execute("SELECT * FROM daily")}
                or current!={r[2]:r for r in out.execute("SELECT * FROM current_values")}
                or out.execute("SELECT 1 FROM daily WHERE stale>today OR stale<0").fetchone()
                or out.execute("SELECT 1 FROM current_values WHERE prior_time>=observed OR rowid>?",
                               (tail[0] if tail else 0,)).fetchone()):
            raise RuntimeError("Projection validation failed")
        if rotate and retained>100000:
            n=min(500,retained-100000)
            removed=out.execute("DELETE FROM events WHERE seq IN (SELECT seq FROM events ORDER BY received,seq LIMIT ?)",(n,)).rowcount
            if n!=removed:
                raise RuntimeError("Inconsistent retained count")
            retained-=removed
            out.execute("INSERT OR REPLACE INTO metadata VALUES('truncated','1'),('limited','1')")
        else:
            removed=0
        out.executemany("INSERT OR REPLACE INTO metadata VALUES(?,?)",
                        [("service",service),("snapshot",stamp.isoformat()),("tail",json.dumps(tail)),("last",last),("retained",str(retained))])

    if removed:
        print("events selected",n,"removed",removed,flush=True)
        if retained>100000:
            from retention import drain
            drain(dest,"events",True,stamp)


if __name__=="__main__":
    status=subprocess.run(["systemctl","is-active","parkbeam-ingress.service"],
                          timeout=3,capture_output=True,text=True)
    capture(SOURCE,DEST,status.stdout.strip() or "unknown",require_archive=True,
            rotate=Path("/etc/parkbeam-rotation/snapshot").is_file())
