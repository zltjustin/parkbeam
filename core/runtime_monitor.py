"""Five-minute sampler. Only the allowlisted summary is shared with parkbeam-admin."""
if __package__:
    from . import example_policy as policy
else:
    import example_policy as policy
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta, UTC
from pathlib import Path

from relationships import report as inspect_links
from backup_watch import LOG, SNAP, inspect
from backup_inbox import BASE, ROOT, SOURCES, BJ, M, size, usage, ro, PATTERN

OUT = Path("/var/lib/parkbeam-monitor")
FLAGS = Path("/etc/parkbeam-rotation")
WATCH = LOG / "operations.sqlite"
ERRORS = Path("/var/lib/parkbeam-errors")
FILES = {**SOURCES, "snapshot": SNAP, "watch": WATCH, "errors": ERRORS/"recent.sqlite"}
SERVICES = ("ingress", "sandbox", "admin-https", "screen-status")
TIMERS = ("admin-snapshot", "inbox-backup", "config-backup", "retain-admin",
          "retain-snapshot", "ingress-watch", "runtime-monitor")
LIMITS = dict(inbox=256*M, publication=int(.75*256*M), snapshot=int(.75*1024*M), status=int(.75*256*M), config=int(.75*256*M))


def command(*args):
    return subprocess.check_output(args, text=True, timeout=5, env={**os.environ, "LC_ALL":"C","TZ":"UTC"})


def timestamp(value):
    if not value or value == "n/a":
        return None
    return datetime.strptime(value[:23], "%a %Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).isoformat()


def jobs():
    names = ["parkbeam-"+n+".service" for n in SERVICES+TIMERS]
    names += ["parkbeam-"+n+".timer" for n in TIMERS]
    fields = "Id,Result,ActiveState,ExecMainExitTimestamp,ActiveEnterTimestamp,NextElapseUSecRealtime"
    raw = command("systemctl","show","-p",fields,*names)
    states = {}
    for part in raw.strip().split("\n\n"):
        row = dict(line.split("=",1) for line in part.splitlines() if "=" in line)
        states[row["Id"]] = row
    result = {}
    for n in SERVICES+TIMERS:
        s = states["parkbeam-"+n+".service"]
        timer = n in TIMERS
        t = states["parkbeam-"+n+".timer"] if timer else s
        last = timestamp(s.get("ExecMainExitTimestamp" if timer else "ActiveEnterTimestamp"))
        result[n] = dict(active=t["ActiveState"]=="active", last=last,
                         ok=s.get("Result")=="success" if last else None,
                         next=timestamp(t.get("NextElapseUSecRealtime")))
    return result


def removals(tasks):
    values = {}
    for scope in ("sandbox","snapshot"):
        key = "retain-"+scope
        last = tasks[key]["last"]
        if not last or not tasks[key]["ok"]:
            continue
        # Restrict records to the last completed run. Never publish journal text.
        end = int(datetime.fromisoformat(last).timestamp())
        log = command("journalctl","-u","parkbeam-"+key+".service","--no-pager","-o","cat",
                      "--since","@"+str(end-1801),"--until","@"+str(end+1),"-n","1000")
        totals = {}
        for line in log.splitlines():
            if line.startswith("Starting "):
                totals.clear()
            match = re.fullmatch(r"(events|actions|outages|incidents|published|publish_errors|publish_actions) selected \d+ removed (\d+)",line)
            if match:
                name, count = match.groups()
                totals[name] = totals.get(name,0)+int(count)
        values.update(totals)
    return values


def resources():
    def ticks():
        a = list(map(int,Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
        return sum(a), a[3]+a[4]
    total, idle = ticks()
    mem = {x.split(":")[0]: int(x.split()[1])*1024 for x in Path("/proc/meminfo").read_text().splitlines()
           if x.startswith(("MemTotal:", "MemAvailable:"))}
    disk = shutil.disk_usage("/")
    time.sleep(.25)
    end, rest = ticks()
    cpu = round(100*(1-(rest-idle)/max(1,end-total)),1)
    return dict(cpu=max(0,min(100,cpu)), ram=mem["MemTotal"], available=mem["MemAvailable"],
                uptime=int(float(Path("/proc/uptime").read_text().split()[0])),
                disk=disk.total, used=disk.used, free=disk.free)


def clean_point(p, root):
    f = root / p["file"]
    match = PATTERN.fullmatch(p["file"])
    if not match or match[1]!=p["name"] or f.is_symlink() or not f.is_file():
        return None
    if size(f)!=p["size"] or f.stat().st_mtime_ns!=p["signature"][2]:
        return None
    return dict(at=datetime.fromisoformat(p["time"]).isoformat(), bytes=size(f),
                kind=match[2], refs=[r for r in ("daily","weekly","version","protected") if r in p["refs"]])


def backups(stamp,free):
    previous = SOURCES["config"].parent/"previous.sqlite"
    pre = size(previous) if previous.is_file() else 0
    used = usage(BASE)+pre
    report, errors = inspect(ROOT,SOURCES,stamp,free,None,used)
    groups = {k:[] for k in SOURCES}
    seen = set()
    for p in json.loads((ROOT/"manifest.json").read_text()):
        point = clean_point(p,ROOT)
        if point and p["file"] not in seen:
            seen.add(p["file"])
            groups[p["name"]].append(point)
    for k, rows in groups.items():
        if len(rows)!=report[k]["count"]:
            raise ValueError("inventory changed")
        rows.sort(key=lambda p:p["at"],reverse=True)
    return dict(errorCopy=size(ERRORS/"backup.sqlite"), bytes=used, groups=groups, previous=pre, legacy=usage(BASE/"ingress"),
                rollback=usage(BASE/"before-repairs-1711"), pending="pending" in report, publicationPending="publication_pending" in report,
                enabled=(FLAGS/"points").is_file()), errors


def volumes():
    result = {}
    for key,path in FILES.items():
        aux = [Path(str(path)+suffix) for suffix in ("-wal","-shm","-journal")]
        main = path.stat().st_size
        extra = sum(f.stat().st_size for f in aux if f.exists())
        result[key] = dict(main=main, extra=extra, total=main+extra, limit=LIMITS.get(key))
    return result


def publication_counts(path):
    with ro(path) as db:
        db.execute("BEGIN")
        total,success,pending=db.execute("""SELECT count(*),count(*) FILTER(
            WHERE result='success' AND finished IS NOT NULL),count(*) FILTER(WHERE finished IS NULL) FROM tasks""").fetchone()
        actions=db.execute("""SELECT (SELECT count(*) FROM field_log)+
            (SELECT count(*) FROM delivery_log WHERE task IS NULL)""").fetchone()[0]
        return dict(published=success,publish_errors=total-success-pending,publish_actions=actions,publish_pending=pending)


def counts():
    def scalar(file,sql):
        with ro(file) as db:
            return int(db.execute(sql).fetchone()[0])
    with ro(SNAP) as db:
        meta = dict(db.execute("SELECT name,value FROM metadata"))
    with ro(SOURCES["status"]) as db:
        sync = db.execute("SELECT finished,ok FROM sync_history ORDER BY seq DESC LIMIT 1").fetchone()
        success = db.execute("SELECT success FROM sync").fetchone()[0]
    return dict(**publication_counts(SOURCES["publication"]),events=int(meta["retained"]), snapshot=meta["snapshot"],
                actions=scalar(SOURCES["config"],"SELECT count(*) FROM actions"),
                outages=scalar(SOURCES["status"],"SELECT count(*) FROM outages WHERE ended IS NOT NULL"),
                incidents=scalar(SOURCES["status"],"SELECT count(*) FROM incidents"),
                sync=scalar(SOURCES["status"],"SELECT count(*) FROM sync_history"),
                errors=scalar(FILES["errors"],"SELECT count(*) FROM errors"),
                batch=scalar(ERRORS/"backup.sqlite","SELECT count(*) FROM errors"),
                attempt=sync[0] if sync else None, ok=bool(sync and sync[1]), success=success)


def history(old, stamp, data):
    today = stamp.astimezone(BJ).date()
    cutoff = (today-timedelta(days=29)).isoformat()
    sizes = {k:v["total"] for k,v in data["files"].items()}
    recent = [r for r in old.get("recent",[]) if 0 < stamp.timestamp()-r[0] <= 87300]
    baseline = next((r for r in reversed(recent) if stamp.timestamp()-r[0]>=86400),None)
    if baseline:
        for k,v in data["files"].items():
            if k in baseline[1]:
                v["delta"] = v["total"]-baseline[1][k]
    recent.append([stamp.timestamp(),sizes])
    days = [d for d in old.get("days",[]) if cutoff<=d["day"]<today.isoformat()]
    days.append(dict(day=today.isoformat(), db=sum(sizes.values()), backup=data["backup"]["bytes"],
                     disk=data["host"]["free"], sizes=sizes))
    data["days"] = days
    return dict(days=days,recent=recent[-310:])


def atomic(name,data,group=None):
    tmp = OUT/(name+".tmp")
    tmp.write_text(json.dumps(data,allow_nan=False))
    if group is not None:
        os.chown(tmp,-1,group)
        tmp.chmod(0o640)
    tmp.replace(OUT/name)


def collect(stamp):
    host = resources()
    tasks = jobs()
    files = volumes()
    backup, errors = backups(stamp,host["free"])
    count = counts()
    with ro(WATCH) as db:
        checked, reason = db.execute("SELECT at,reason FROM operations ORDER BY seq DESC LIMIT 1").fetchone()
    issues = []
    def add(code,level="warn"):
        issues.append([code,level])
    for err in errors:
        if err in ("budget","root","config pending","publication pending","snapshot size"):
            add(err,"bad" if err=="root" else "warn")
        elif re.fullmatch("(inbox|status|config|publication) (schema|below two|size|daily overdue|missing or changed)",err):
            add(err,"warn" if err.endswith(("two","size")) else "bad")
        else:
            add("backup failure","bad")
    reasons = json.loads(reason)
    if "root forecast" in reasons:
        add("forecast")
    if any(x.startswith("monitor ") for x in reasons):
        add("watch error","bad")
    if (stamp-datetime.fromisoformat(checked)).total_seconds()>policy.MONITOR_FRESH:
        add("watch stale","gray")
    for k,t in tasks.items():
        if not t["active"]:
            add(k,"bad")
        elif k=="ingress-watch" and t["ok"] is False:
            if not reasons or not all(x.endswith("below two") for x in reasons):
                add(k,"bad")
        elif k!="runtime-monitor" and t["ok"] is False:
            add(k,"bad")
    if not count["ok"] or not count["success"] or (stamp-datetime.fromisoformat(count["success"])).total_seconds()>policy.SYNC_FRESH:
        add("sync")
    if (stamp-datetime.fromisoformat(count["snapshot"])).total_seconds()>policy.SNAPSHOT_FRESH:
        add("snapshot delay")
    enabled = {n:(FLAGS/n).is_file() for n in ("sandbox","snapshot")}
    links=None
    if "published" in count:
        links=inspect_links(FILES)
        if links["counts"] is None:
            add("relations unknown","gray")
        elif any(links["counts"].values()):
            add("relations","bad")
        enabled["publication"]=enabled["sandbox"] and (FLAGS/"publication").is_file()
    if not all(enabled.values()) or not backup["enabled"]:
        add("rotation")
    return dict(version=1,relations=links,at=stamp.isoformat(),checked=checked,host=host,files=files,
                backup=backup,counts=count,tasks=tasks,removed=removals(tasks),enabled=enabled,issues=issues)


if __name__=="__main__":
    import grp
    stamp = datetime.now(UTC)
    gid = grp.getgrnam("parkbeam-admin").gr_gid
    marker = OUT/"failed"
    try:
        data = collect(stamp)
        path = OUT/"history.json"
        old = json.loads(path.read_text()) if path.exists() else {}
        atomic("history.json",history(old,stamp,data))
        atomic("summary.json",data,gid)
        marker.unlink(missing_ok=True)
    except Exception:
        atomic("failed",True,gid)
        raise
