"""Read-only checks on recovery points, bounded project-only operational log."""
if __package__:
    from . import example_policy as policy
else:
    import example_policy as policy
from backup_inbox import (BASE,ROOT,G,M,BJ,SOURCES,ro,revision,publication_revision,usage,size,now)
from datetime import datetime,timedelta
from pathlib import Path
import json
import shutil
import subprocess
import sqlite3
from contextlib import closing

LOG=Path("/var/lib/parkbeam-watch")
SNAP=Path("/var/lib/parkbeam-admin/snapshot-v2.sqlite")


def inspect(root,sources,stamp,free,trend,used,snapshot=SNAP):
    manifest=json.loads((root/"manifest.json").read_text())
    errors=[]
    report=dict(bytes=used,free=free,thresholds=dict(root=policy.RESERVE,budget_warning=policy.WARNING,
                daily_minutes=policy.DAILY_MINUTES,pending_minutes=policy.PENDING_MINUTES,source=256*M))
    if used>=policy.WARNING:
        errors.append("budget")
    if free<policy.RESERVE:
        errors.append("root")
    if trend and stamp-trend[0]>=timedelta(days=1):
        growth=(trend[1]-free)*86400/(stamp-trend[0]).total_seconds()
        if growth>0 and free-growth*30<=policy.RESERVE:
            errors.append("root forecast")
    for name,path in sources.items():
        rows=[]
        for p in manifest:
            if p["name"]!=name:
                continue
            f=root/p["file"]
            if (f.parent!=root or f.is_symlink() or not f.is_file() or size(f)!=p["size"]
                    or f.stat().st_mtime_ns!=p["signature"][2]):
                errors.append(name+" missing or changed")
            else:
                rows.append(p)
        daily=next((r["time"] for r in rows if r["kind"]=="daily"),None)
        report[name]=dict(count=len(rows),oldest=rows[-1]["time"] if rows else None,
                          latest=rows[0]["time"] if rows else None,daily=daily,
                          bytes=sum(r["size"] for r in rows))
        if len(rows)<2:
            errors.append(name+" below two")
        if not daily or stamp-datetime.fromisoformat(daily)>timedelta(minutes=policy.DAILY_MINUTES):
            errors.append(name+" daily overdue")
        report[name]["live_bytes"]=size(path)
        if size(path)>=(256*M if name=="inbox" else .75*256*M):
            errors.append(name+" size")
        if name=="publication":
            with ro(path) as db:
                db.execute("BEGIN")
                version=publication_revision(db)
                done=rows[0]["water"] if rows else 0
                if not version:
                    errors.append("publication schema")
                elif version!=done:
                    first=db.execute("SELECT at FROM publication_changes WHERE revision>? ORDER BY revision LIMIT 1",(done,)).fetchone()
                    report["publication_pending"]=first[0] if first else None
                    if not first or stamp-datetime.fromisoformat(first[0])>timedelta(minutes=policy.PENDING_MINUTES):
                        errors.append("publication pending")
        if name=="config":
            with ro(path) as db:
                db.execute("BEGIN")
                v=revision(db)
                ack=rows[0]["water"] if rows else 0
                if v!=ack:
                    first=db.execute("SELECT min(at) FROM pending WHERE version>?",(ack,)).fetchone()[0] if v else None
                    report["pending"]=first
                    if not first or stamp-datetime.fromisoformat(first)>timedelta(minutes=policy.PENDING_MINUTES):
                        errors.append("config pending")
    if snapshot.exists():
        report["snapshot_bytes"]=size(snapshot)
        if size(snapshot)>=.75*G:
            errors.append("snapshot size")
    for m in ("daily","change"):
        if (root/(m+".error")).exists():
            errors.append(m+" "+(root/(m+".error")).read_text()[:400])
    if any(stamp.timestamp()-p.stat().st_mtime>600 for p in root.glob("*.partial")):
        errors.append("partial file; check task")
    return report,errors


def record(db,stamp,free,report,errors):
    day=stamp.astimezone(BJ).date()
    db.execute("INSERT OR IGNORE INTO trend VALUES(?,?,?)",(day.isoformat(),stamp.isoformat(),free))
    db.execute("DELETE FROM trend WHERE day<?",((day-timedelta(days=7)).isoformat(),))
    msg=json.dumps(errors)
    info=json.dumps(report)[:4096]
    prev=db.execute("SELECT reason FROM operations ORDER BY seq DESC LIMIT 1").fetchone()
    if prev and prev[0]==msg:
        db.execute("UPDATE operations SET at=?,times=times+1,info=? WHERE seq=(SELECT max(seq) FROM operations)",
                   (stamp.isoformat(),info))
    else:
        db.execute("INSERT INTO operations(at,reason,info,times) VALUES(?,?,?,1)",(stamp.isoformat(),msg,info))
    db.execute("""DELETE FROM operations WHERE seq IN (SELECT seq FROM operations WHERE at<?
        OR seq NOT IN (SELECT seq FROM operations ORDER BY seq DESC LIMIT 2000) ORDER BY seq LIMIT 500)""",
        ((stamp-timedelta(days=90)).isoformat(),))


def jobs(report,errors):
    units=["inbox-backup","config-backup","admin-snapshot"]
    for scope in ("sandbox","snapshot"):
        if (Path("/etc/parkbeam-rotation")/scope).is_file():
            units.append("retain-"+scope)
    for name in units:
        unit="parkbeam-"+name
        timer=subprocess.run(["systemctl","is-active","--quiet",unit+".timer"],timeout=5)
        result=subprocess.check_output(["systemctl","show",unit+".service",
                "-p","Result,ExecMainExitTimestamp,ExecMainStatus"],text=True,timeout=5)
        state=dict(line.split("=",1) for line in result.splitlines() if "=" in line)
        report[unit]=state
        if timer.returncode:
            errors.append(unit+" timer")
        if state.get("Result")!="success":
            errors.append(unit+" task")


def main():
    stamp=now()
    free=shutil.disk_usage("/").free
    with closing(sqlite3.connect(LOG/"operations.sqlite")) as db,db:
        db.execute("PRAGMA max_page_count="+str(128*M//db.execute("PRAGMA page_size").fetchone()[0]))
        db.executescript("""CREATE TABLE IF NOT EXISTS operations(seq INTEGER PRIMARY KEY,at TEXT,reason TEXT,info TEXT,times INTEGER);
          CREATE TABLE IF NOT EXISTS trend(day TEXT PRIMARY KEY,at TEXT,free INTEGER);""")
        row=db.execute("SELECT at,free FROM trend WHERE day>=? ORDER BY day LIMIT 1",
                       ((stamp.astimezone(BJ).date()-timedelta(days=7)).isoformat(),)).fetchone()
        trend=(datetime.fromisoformat(row[0]),row[1]) if row else None
        try:
            previous=SOURCES["config"].parent/"previous.sqlite"
            used=usage(BASE)+(size(previous) if previous.exists() else 0)
            report,errors=inspect(ROOT,SOURCES,stamp,free,trend,used)
            jobs(report,errors)
        except Exception as exc:
            report,errors={},["monitor "+type(exc).__name__]
        print(json.dumps([report,errors]),flush=True)
        record(db,stamp,free,report,errors)
    if errors:
        raise SystemExit(1)


if __name__=="__main__":
    main()
