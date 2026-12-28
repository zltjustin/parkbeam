"""Local history only. Dry run unless explicitly enabled."""
import argparse
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

TARGETS={"events":Path("/var/lib/parkbeam-admin/snapshot-v2.sqlite"),
         "actions":Path("/var/lib/parkbeam-lots/parking_config.sqlite"),
         "outages":Path("/var/lib/parkbeam-screen-status/status.sqlite"),
         "incidents":Path("/var/lib/parkbeam-screen-status/status.sqlite")}
RULES={"events":("received",14,25000),"actions":("at",45,500),
       "outages":("ended",90,2500),"incidents":("last",14,50)}


def candidates(db,table,now,limit=500):
    col,days,cap=RULES[table]
    cutoff=(now.astimezone(UTC)-timedelta(days=days)).isoformat()
    if table=="events":
        if db.execute("PRAGMA user_version").fetchone()[0]!=2:
            raise RuntimeError("Not v2")
        meta=dict(db.execute("SELECT * FROM metadata"))
        count=int(meta["retained"])
        if not meta.get("snapshot") or not meta.get("tail"):
            raise RuntimeError("Incomplete projection")
        # The two conditions select overlapping prefixes in the same ordering.
        excess=max(0,count-cap)
        rows=db.execute("SELECT seq,received FROM events ORDER BY received,seq LIMIT ?",(min(count,limit),))
        return [seq for i,(seq,t) in enumerate(rows) if i<excess or t<cutoff]
    per=",row_number() over(partition by screen order by ended desc,seq desc) local_no" if table=="outages" else ",1 local_no"
    return [r[0] for r in db.execute(f"""SELECT seq FROM (
        SELECT seq,{col},row_number() over(order by {col} desc,seq desc) n {per}
        FROM {table} WHERE {col} IS NOT NULL)
        WHERE {col}<? OR n>? OR local_no>50 ORDER BY {col},seq LIMIT ?""",(cutoff,cap,limit))]


def rotate(path,table,now,apply=False):
    if path.is_symlink() or path.resolve()!=path.absolute():
        raise RuntimeError("Unsafe history target")
    mode="rw" if apply else "ro"
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode="+mode,uri=True,timeout=.08)) as db, db:
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        ids=candidates(db,table,now,500 if apply else 2147483647)
        if not apply:
            return len(ids),0
        n=db.executemany(f"DELETE FROM {table} WHERE seq=?",[(i,) for i in ids]).rowcount
        if n!=len(ids):
            raise RuntimeError("Deletion mismatch")
        if table=="events":
            db.execute("INSERT OR REPLACE INTO metadata VALUES('limited','1')")
            if n:
                db.execute("UPDATE metadata SET value=value-? WHERE name='retained'",(n,))
                db.execute("INSERT OR REPLACE INTO metadata VALUES('truncated','1')")
        return len(ids),n


def drain(path,table,apply,now=None):
    now=now or datetime.now(UTC)
    while True:
        try:
            selected,n=rotate(path,table,now,apply)
        except sqlite3.OperationalError:
            print(table,"busy or unavailable, deferred",flush=True)
            raise
        print(table,"selected",selected,"removed",n,flush=True)
        if n<500:
            return
        time.sleep(.03)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("scope",choices=("snapshot","sandbox"))
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    if args.apply and not (Path("/etc/parkbeam-rotation")/args.scope).is_file():
        parser.error("rotation not enabled")
    for name,path in TARGETS.items():
        if (name=="events")==(args.scope=="snapshot"):
            drain(path,name,args.apply)
