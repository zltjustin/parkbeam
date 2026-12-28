"""Bound completed publication history. Never deletes the current profiles or templates."""
import argparse
import os
import sys
import json
import sqlite3
import time
from contextlib import closing,contextmanager
from datetime import datetime, UTC, timedelta
from pathlib import Path

if __name__=="__main__" and sys.flags.isolated and os.name=="posix":
    # The installed helper uses the fixed, root-owned backup implementation.
    sys.path.insert(0,"/opt/parkbeam-bridge/releases/sample")
    import backup_inbox as backup
else:
    from core import backup_inbox as backup

DB=Path("/var/lib/parkbeam-publication/publication.sqlite")
ACK=Path("/var/lib/parkbeam-backup-ack/publication")
FLAG=Path("/etc/parkbeam-rotation/publication")
from core.example_policy import PUBLICATION_LIMITS as LIMITS
BATCH=500


def candidates(db,key,now,proof,limit):
    days,cap=LIMITS[key]
    cutoff=(now-timedelta(days=days)).isoformat()
    if key=="publish_actions":
        return db.execute("""SELECT kind,id FROM (
            SELECT *,row_number() OVER(ORDER BY at DESC,kind,id DESC) AS n FROM (
                SELECT 'field' kind,seq id,at FROM field_log
                UNION ALL SELECT 'switch',rowid,at FROM delivery_log WHERE task IS NULL))
            WHERE (at<? OR n>?) AND at<=? AND id<=CASE kind WHEN 'field' THEN ? ELSE ? END
            ORDER BY at,id LIMIT ?""",(cutoff,cap,proof["time"],proof["last_field"],proof["last_log"],limit)).fetchall()
    return db.execute("""WITH ranked AS (
            SELECT id,finished,screen,result,
                row_number() OVER(ORDER BY finished DESC,id DESC) AS n
            FROM tasks WHERE finished IS NOT NULL AND (result='success')=?
            AND result IN ('success','offline','failed','invalid','unknown','timeout','late','cancelled')
        ), protected AS (
            SELECT max(id) id FROM tasks WHERE finished IS NOT NULL AND result='success' GROUP BY screen
            UNION SELECT max(id) FROM tasks WHERE finished IS NOT NULL AND origin='test' GROUP BY screen
            UNION SELECT max(id) FROM tasks WHERE finished IS NOT NULL AND origin='auto' AND result='success' GROUP BY screen
            UNION SELECT max(id) FROM tasks WHERE finished IS NOT NULL AND result IN ('success','failed','offline') GROUP BY screen
            UNION SELECT json_extract(data,'$.pending') FROM profiles)
        SELECT id FROM ranked WHERE (finished<? OR n>?) AND finished<=? AND id<=?
        AND id NOT IN (SELECT id FROM protected WHERE id IS NOT NULL)
        ORDER BY finished,id LIMIT ?""",(key=="published",cutoff,cap,proof["time"],proof["last_task"],limit)).fetchall()


def drop_privileges():
    import pwd
    user=pwd.getpwnam("parkbeam-admin")
    if not user.pw_uid or not user.pw_gid:
        raise RuntimeError("Invalid maintenance identity")
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    if os.getresuid()!=(user.pw_uid,)*3 or os.getresgid()!=(user.pw_gid,)*3:
        raise RuntimeError("Failed to drop privileges")


@contextmanager
def verified_points(path,ack,now,root):
    if path.is_symlink() or path.resolve()!=path.absolute() or ack.is_symlink():
        raise RuntimeError("Unsafe publication path")
    if root is None:
        if path!=DB or ack!=ACK:
            raise RuntimeError("Explicit recovery directory required for isolated databases")
        root=backup.ROOT
    if (path==DB or ack==ACK or root==backup.ROOT) and (path,ack,root)!=(DB,ACK,backup.ROOT):
        raise RuntimeError("Mixed maintenance paths")
    with backup.lock(root,read_only=True):
        manifest=root/"manifest.json"
        if manifest.is_symlink() or any((root/name).exists() for name in ("daily.error","change.error","publication.partial","manifest.json.new")):
            raise RuntimeError("Backup incomplete or unsafe")
        meta=json.loads(ack.read_text("utf8"))
        expected=[r for r in json.loads(manifest.read_text("utf8")) if r["name"]=="publication"]
        # No cached signatures: recompute hashes, SQLite integrity, associations and watermarks.
        rows=backup.inventory(root,only="publication")
        if len(rows)<2 or len(rows)!=meta["count"] or len(rows)!=len(expected):
            raise RuntimeError("Publication recovery point count changed")
        if len({r["signature"][0] for r in rows})!=len(rows):
            raise RuntimeError("Duplicate recovery files")
        for row,entry in zip(rows,expected):
            if any(entry.get(k)!=v for k,v in row.items()):
                raise RuntimeError("Publication inventory mismatch")
        daily=next((r for r in rows if r["kind"]=="daily"),None)
        fields=("time","last_task","last_field","last_log","water")
        if not daily or {k:daily[k] for k in fields}!=meta["daily"] or rows[0]["water"]!=meta["version"]:
            raise RuntimeError("Invalid publication backup receipt")
        check_age(meta,now)
        if path==DB:
            # Keep only the open read-only flock. Never open the live DB as root.
            drop_privileges()
        yield meta


def check_age(meta,now):
    if not timedelta(0)<=now-datetime.fromisoformat(meta["daily"]["time"])<=timedelta(hours=26):
        raise RuntimeError("Current daily backup required")


def rotate(path,ack,key,now,apply=False,*,root=None):
    with verified_points(path,ack,now,root) as meta:
        return _rotate(path,meta,key,now,apply)


def _rotate(path,meta,key,now,apply):
    check_age(meta,now)
    proof=meta["daily"]
    now=now.astimezone(UTC)
    uri=path.resolve().as_uri()+("?mode=rw" if apply else "?mode=ro")
    with closing(sqlite3.connect(uri,uri=True,timeout=.08)) as db,db:
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        current=db.execute("SELECT max(revision) FROM publication_changes").fetchone()[0]
        if not current or current!=meta["version"]:
            raise RuntimeError("Publication changes not backed up")
        ids=candidates(db,key,now,proof,BATCH if apply else -1)
        if not apply:
            return len(ids),0
        if key=="publish_actions":
            n=db.executemany("DELETE FROM field_log WHERE seq=?",[(i,) for k,i in ids if k=="field"]).rowcount
            n+=db.executemany("DELETE FROM delivery_log WHERE task IS NULL AND rowid=?",[(i,) for k,i in ids if k=="switch"]).rowcount
        else:
            db.executemany("DELETE FROM delivery_log WHERE task=?",ids)
            if db.executemany("DELETE FROM delivery WHERE task=?",ids).rowcount!=len(ids):
                raise RuntimeError("Missing publication link")
            n=db.executemany("DELETE FROM tasks WHERE id=? AND finished IS NOT NULL",ids).rowcount
        if n!=len(ids):
            raise RuntimeError("Unexpected publication count")
        return n,n


def drain(path=DB,ack=ACK,apply=False,now=None,*,root=None):
    with verified_points(path,ack,now or datetime.now(UTC),root) as meta:
        _drain(path,meta,apply,now)


def _drain(path,meta,apply,now):
    for key in LIMITS:
        while True:
            selected,n=_rotate(path,meta,key,now or datetime.now(UTC),apply)
            print(key,"selected",selected,"removed",n,flush=True)
            if n<BATCH:
                break
            time.sleep(.03)
    if apply:
        # Only discard acknowledged queue entries. Keep the latest version as a watermark.
        version=meta["version"]
        with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=.08)) as db:
            while True:
                with db:
                    n=db.execute("""DELETE FROM publication_changes WHERE revision IN (
                        SELECT revision FROM publication_changes WHERE revision<? AND revision<
                        (SELECT max(revision) FROM publication_changes) LIMIT 500)""",(version,)).rowcount
                if n<BATCH:
                    break
                time.sleep(.03)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    if not args.apply or FLAG.is_file():
        drain(apply=args.apply)
    else:
        print("Publication rotation disabled")
