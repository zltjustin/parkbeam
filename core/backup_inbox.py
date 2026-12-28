"""SQLite recovery points. Only fixed production sources are exposed by the CLI."""
if __package__:
    from . import example_policy as policy
else:
    import example_policy as policy
import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, UTC, timezone, timedelta
from pathlib import Path

G=1024**3
M=1024**2
BJ=timezone(timedelta(hours=8))
BASE=Path("/var/backups/parkbeam-bridge")
ROOT=BASE/"points-v2"
ACK=Path("/var/lib/parkbeam-backup-ack/version")
SOURCES={"inbox":Path("/var/lib/parkbeam-bridge/ingress/inbox.sqlite"),
         "config":Path("/var/lib/parkbeam-lots/parking_config.sqlite"),
         "publication":Path("/var/lib/parkbeam-publication/publication.sqlite"),
         "status":Path("/var/lib/parkbeam-screen-status/status.sqlite")}
FORMAT="%Y%m%dT%H%M%S%f"
PATTERN=re.compile(r"(inbox|status|config|publication)-(daily|change)-(\d{8}T\d{12})-([0-9a-f]{64})\.sqlite")


def now():
    return datetime.now(UTC)


def ro(path):
    return closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.2))


def require(ok,message):
    if not ok:
        raise RuntimeError(message)


def revision(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='config_revision'").fetchone():
        return db.execute("SELECT version FROM config_revision WHERE id=1").fetchone()[0]
    return 0


def publication_revision(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_changes'").fetchone():
        return 0  # first deployed schema, before publication version tracking
    return db.execute("SELECT coalesce(max(revision),0) FROM publication_changes").fetchone()[0]


def verify_publication(db, version):
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    require({"profiles","tasks","delivery","delivery_log","field_log"}<=tables,"publication schema")
    require(db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='one_pending'").fetchone(),"publication pending index")
    require(not db.execute("""SELECT 1 FROM profiles WHERE NOT json_valid(data)
            OR json_type(data)!='object' OR json_type(data,'$.revision') IS NOT 'integer'
            OR json_type(data,'$.pending') IS NOT 'integer'
            OR json_type(data,'$.template') NOT IN ('null','object') LIMIT 1""").fetchone(),"publication profile")
    require(not db.execute("""SELECT 1 FROM delivery d LEFT JOIN tasks t ON t.id=d.task
            WHERE t.id IS NULL OR t.screen IS NOT 'SIM-'||d.device OR NOT json_valid(d.desired)
            OR NOT json_valid(t.config) LIMIT 1""").fetchone(),"publication delivery")
    require(not db.execute("""SELECT 1 FROM tasks t LEFT JOIN delivery d ON d.task=t.id
            WHERE d.task IS NULL LIMIT 1""").fetchone(),"publication task")
    require(not db.execute("""SELECT 1 FROM delivery_log l LEFT JOIN tasks t ON l.task=t.id
            WHERE l.task IS NOT NULL AND t.id IS NULL LIMIT 1""").fetchone(),"publication log")
    require(not db.execute("""SELECT 1 FROM profiles p LEFT JOIN tasks t
            ON t.id=json_extract(p.data,'$.pending') AND t.screen=p.screen
            WHERE json_extract(p.data,'$.pending')!=0 AND (t.id IS NULL OR t.finished IS NOT NULL)
            LIMIT 1""").fetchone(),"publication pending")
    require(not db.execute("""SELECT 1 FROM tasks t LEFT JOIN profiles p ON p.screen=t.screen
            WHERE t.finished IS NULL AND json_extract(p.data,'$.pending') IS NOT t.id LIMIT 1""").fetchone(),
            "publication unfinished")
    if "publication_changes" in tables:
        require("display_templates" in tables and publication_revision(db)>0,"publication version")
    if "display_templates" in tables:
        require(not db.execute("""SELECT 1 FROM display_templates WHERE NOT json_valid(style)
                OR json_type(style)!='object' OR tested NOT IN (0,1) LIMIT 1""").fetchone(),"template")
    return dict(schema=version,water=publication_revision(db),
                last_task=db.execute("SELECT coalesce(max(id),0) FROM tasks").fetchone()[0],
                last_field=db.execute("SELECT coalesce(max(seq),0) FROM field_log").fetchone()[0],
                last_log=db.execute("SELECT coalesce(max(rowid),0) FROM delivery_log").fetchone()[0])


def verify(db,name):
    require(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and
            not db.execute("PRAGMA foreign_key_check").fetchone(),"integrity")
    version=db.execute("PRAGMA user_version").fetchone()[0]
    if name=="publication":
        return verify_publication(db,version)
    if name=="inbox":
        require(db.execute("SELECT 1 FROM sqlite_master WHERE type='view' AND name='production_events'").fetchone(),"view")
        require(not db.execute("""SELECT 1 FROM latest l LEFT JOIN production_events e ON l.id=e.id
            WHERE e.id IS NULL OR e.lot!=l.lot OR l.observed!=e.observed OR e.outcome!='ACCEPTED' LIMIT 1""").fetchone(),"latest")
        require(not db.execute("""SELECT 1 FROM production_events e LEFT JOIN latest l ON l.lot=e.lot
            WHERE l.id IS NULL OR e.observed>l.observed OR (e.observed=l.observed AND l.id!=e.id)
            OR json_extract(e.body,'$.sampleRef') IS NOT e.id OR json_extract(e.body,'$.siteRef') IS NOT e.lot
            OR e.outcome NOT IN ('ACCEPTED','STALE') LIMIT 1""").fetchone(),"event association")
        # Only keyed existence checks for the isolated dedup identifiers.
        require(not db.execute("""SELECT 1 FROM legacy_ids WHERE NOT EXISTS
            (SELECT 1 FROM inbox WHERE inbox.id=legacy_ids.id)""").fetchone(),"legacy reference")
        water=db.execute("SELECT max(rowid),count(*) FROM production_events").fetchone()
        return dict(schema=version,water=list(water),isolated=db.execute("SELECT count(*) FROM legacy_ids").fetchone()[0])
    if name=="config":
        require(version==1 and not db.execute("""SELECT 1 FROM bindings b LEFT JOIN lots l ON b.lot=l.id
          LEFT JOIN screens s ON s.id=b.screen WHERE s.id IS NULL OR s.deleted!=0 OR l.id IS NULL""").fetchone(),"binding")
        require(not db.execute("SELECT 1 FROM lots WHERE enabled NOT IN (0,1) OR id IN (SELECT id FROM removed)").fetchone(),"lot")
        return dict(schema=version,water=revision(db),actions=db.execute("SELECT max(seq) FROM actions").fetchone()[0])
    require(name=="status","unknown source")
    require(db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='one_open'").fetchone(),"one_open")
    require(not db.execute("""SELECT 1 FROM outages WHERE ended IS NULL GROUP BY screen HAVING count(*)>1""").fetchone()
            and not db.execute("""SELECT 1 FROM outages o LEFT JOIN status s ON o.screen=s.id
            WHERE (ended IS NULL AND (s.id IS NULL OR s.online!=0)) OR ended<started""").fetchone()
            and not db.execute("""SELECT 1 FROM status WHERE online=0 AND NOT EXISTS
            (SELECT 1 FROM outages WHERE screen=status.id AND ended IS NULL)""").fetchone(),"outages")
    success=db.execute("SELECT success FROM sync WHERE id=1").fetchone()[0]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='trusted'").fetchone():
        trusted=db.execute("SELECT at,states FROM trusted").fetchone()
        if trusted:
            require(trusted[0]==success and json.loads(trusted[1])==dict(db.execute("SELECT id,online FROM status")),"trusted")
    return dict(schema=version,water=success,attempt=db.execute("SELECT max(seq) FROM sync_history").fetchone()[0])


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def atomic(path,value):
    tmp=path.with_name(path.name+".new")
    require(not tmp.is_symlink() and not path.is_symlink(),"unsafe path")
    with tmp.open("w",encoding="utf8") as f:
        json.dump(value,f,sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    if path.name in ("version","publication"):
        tmp.chmod(0o644)
    tmp.replace(path)
    if os.name=="posix":
        fd=os.open(path.parent,os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


@contextmanager
def lock(root, *, read_only=False):
    require(root.is_dir() and root.resolve()==root and not (root/"lock").is_symlink(),"backup directory")
    if os.name=="posix":
        require(root.stat().st_mode&0o077==0 and root.stat().st_uid==os.geteuid(),"backup permissions")
    with (root/"lock").open("rb" if read_only and os.name=="posix" else "a+b") as f:
        if os.name=="nt":
            import msvcrt
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


def size(path):
    st=path.stat()
    return max(st.st_size,getattr(st,"st_blocks",0)*512)


def usage(base):
    return sum(size(p) for p in base.rglob("*") if not p.is_symlink() and p.is_file())


def inventory(root,cache=None,skip_unchanged=False,changing=None,*,only=None):
    # Cache only inside this locked run. Invalidate on file identity or stat changes.
    cache={} if cache is None else cache
    saved={}
    if skip_unchanged and (root/"manifest.json").is_file():
        try:
            saved={r["file"]:r for r in json.loads((root/"manifest.json").read_text())}
        except (KeyError,TypeError,ValueError):
            pass
    points=[]
    for p in root.glob("*.sqlite"):
        match=PATTERN.fullmatch(p.name)
        require(match and not p.is_symlink() and p.is_file(),"unexpected file")
        name,kind,stamp,checksum=match.groups()
        if only is not None and name!=only:
            continue
        st=p.stat()
        identity=(p.name,st.st_ino,st.st_mtime_ns,st.st_size)
        signature=[st.st_ino,st.st_ctime_ns,st.st_mtime_ns,st.st_size]
        # A change job can only prune its own source. Revalidate everything daily.
        if changing!=name and saved.get(p.name,{}).get("signature")==signature:
            points.append(saved[p.name])
            continue
        if identity in cache:
            points.append(cache[identity])
            continue
        require(checksum==digest(p),"point changed")
        with ro(p) as db:
            meta=verify(db,name)
        at=datetime.strptime(stamp,FORMAT).replace(tzinfo=UTC)
        points.append(dict(file=p.name,name=name,kind=kind,time=at.isoformat(),size=size(p),signature=signature,**meta))
        cache[identity]=points[-1]
    # A daily and change point can share the same clock tick. Prefer the
    # higher committed revision regardless of directory enumeration order.
    return sorted(points,key=lambda r:(r["time"],r["water"] if r["name"] in ("config","publication") else -1),reverse=True)


def plan(points,capacity=policy.POINT_LIMIT):
    refs={}
    protected=set()
    for name in SOURCES:
        rows=sorted([p for p in points if p["name"]==name],key=lambda p:p["time"],reverse=True)
        protected.update(p["file"] for p in rows[:2])
        days=set()
        weeks=set()
        changes=set()
        for p in rows:
            day=datetime.fromisoformat(p["time"]).astimezone(BJ).date()
            labels=[]
            if p["kind"]=="daily":
                if day not in days and len(days)<policy.DAILY_POINTS:
                    labels.append("daily")
                    days.add(day)
                if name!="config" and day.weekday()==0 and day not in weeks and len(weeks)<policy.WEEKLY_POINTS:
                    labels.append("weekly")
                    weeks.add(day)
            if name in ("config","publication") and p["water"] and p["water"] not in changes and len(changes)<policy.VERSIONS:
                labels.append("version")
                changes.add(p["water"])
            if p["file"] in protected:
                labels.append("protected")
            refs[p["file"]]=labels
    keep=[p for p in points if refs[p["file"]]]
    # Discard replaceable points first. Always retain the newest two per source.
    order=sorted(keep,key=lambda p:("weekly" in refs[p["file"]],p["time"]))
    for p in order:
        over_inbox=sum(q["size"] for q in keep if q["name"]=="inbox")>policy.EVENT_LIMIT
        if sum(q["size"] for q in keep)<=capacity and not over_inbox:
            break
        if over_inbox and p["name"]!="inbox":
            continue
        if p["file"] not in protected:
            keep.remove(p)
            refs[p["file"]]=[]
    require(sum(p["size"] for p in keep if p["name"]=="inbox")<=policy.EVENT_LIMIT,"inbox reserve")
    require(sum(p["size"] for p in keep)<=capacity,"protected points exceed capacity")
    return refs


def copy_one(root,name,source,kind,clock,free,previous=None):
    tmp=root/(name+".partial")
    require(not tmp.is_symlink() and not source.is_symlink() and source.is_file(),"invalid path")
    tmp.unlink(missing_ok=True)
    journal=tmp.with_name(tmp.name+"-journal")
    require(not journal.is_symlink(),"unsafe journal")
    journal.unlink(missing_ok=True)
    used=usage(root.parent)
    if previous and previous.exists():
        used+=size(previous)
    available=min(2*G,policy.BUDGET-used-2*M,free(root)-policy.RESERVE-2*M)
    start=time.monotonic()
    def check(status,left,total):
        require(total*page<=available and time.monotonic()-start<600,"backup limit")
    with ro(source) as db:
        page=db.execute("PRAGMA page_size").fetchone()[0]
        check(0,0,db.execute("PRAGMA page_count").fetchone()[0])
        tmp.touch(mode=0o600,exist_ok=False)
        isolated=db.execute("SELECT count(*) FROM legacy_ids").fetchone()[0] if name=="inbox" else None
        with closing(sqlite3.connect(tmp)) as target:
            db.backup(target,pages=128,progress=check,sleep=.05)
            verified=verify(target,name)
            require(verified.get("isolated")==isolated,"isolation changed")
    require(size(tmp)<=available,"quota")
    checksum=digest(tmp)
    stamp=clock().astimezone(UTC).strftime(FORMAT)
    dest=root/f"{name}-{kind}-{stamp}-{checksum}.sqlite"
    require(not dest.exists(),"point exists")
    tmp.rename(dest)
    return dest


def current_point(root,row,name,wanted):
    if row["name"]!=name or row["water"]!=wanted:
        return False
    match=PATTERN.fullmatch(row["file"])
    if not match or match[1]!=name:
        return False
    path=root/row["file"]
    if path.is_symlink() or not path.is_file():
        return False
    st=path.stat()
    return row["signature"]==[st.st_ino,st.st_ctime_ns,st.st_mtime_ns,st.st_size]


def run(root=ROOT,sources=SOURCES,kind="daily",clock=now,free=lambda p:shutil.disk_usage(p).free,
        apply=False,ack=ACK):
    with lock(root):
        require(kind in ("daily","change"),"bad layer")
        if kind=="daily" and "publication" in sources:
            # Revoke the prior cleanup receipt before starting a new daily run.
            # A partial run must never be mistaken for a fresh daily backup.
            atomic(ack.with_name("publication"),dict(version=-1,daily=None,count=0))
        entries=[]
        if kind=="change" and not (root/"change.error").exists():
            try:
                entries=json.loads((root/"manifest.json").read_text())
            except (OSError,ValueError):
                pass
        cache={}
        errors={}
        for name,path in sources.items():
            if kind=="change" and name not in ("config","publication"):
                continue
            try:
                if kind=="change":
                    require(not path.is_symlink() and path.is_file(),"invalid source")
                    with ro(path) as db:
                        wanted=revision(db) if name=="config" else publication_revision(db)
                    if not wanted:
                        continue
                    try:
                        recorded=int(ack.read_text()) if name=="config" else json.loads(ack.with_name("publication").read_text())["version"]
                        if recorded==wanted and any(current_point(root,r,name,wanted) for r in entries):
                            continue
                    except (OSError,KeyError,TypeError,ValueError):
                        pass
                points=inventory(root,cache,kind=="change",name)
                existing=[p for p in points if p["name"]==name]
                today=clock().astimezone(BJ).date()
                done=any(p["kind"]=="daily" and datetime.fromisoformat(p["time"]).astimezone(BJ).date()==today for p in existing)
                if (kind=="daily" and not done) or (kind=="change" and not any(p["water"]==wanted for p in existing)):
                    previous=sources["config"].parent/"previous.sqlite" if "config" in sources else None
                    copy_one(root,name,path,kind,clock,free,previous)
                    points=inventory(root,cache,kind=="change",name)
                extra=usage(root.parent)-sum(p["size"] for p in points)
                previous=sources["config"].parent/"previous.sqlite" if "config" in sources else None
                if previous and previous.exists():
                    extra+=size(previous)
                refs=plan(points,policy.POINT_LIMIT-extra-2*M)
                remove=[p for p in points if p["name"]==name and not refs[p["file"]]]
                print(name,"remove",[(p["file"],p["size"]) for p in remove],"apply",apply,flush=True)
                def publish():
                    atomic(root/"manifest.json",[p|dict(refs=refs[p["file"]]) for p in points])
                publish()
                if apply and remove:
                    for p in remove:
                        (root/p["file"]).unlink()
                        points.remove(p)
                    publish()
                if name=="config":
                    actual=next(p["water"] for p in points if p["name"]=="config")
                    atomic(ack,actual)
                if name=="publication":
                    rows=[r for r in points if r["name"]==name]
                    daily=next((p for p in rows if p["kind"]=="daily"),None)
                    if kind=="change" and (root/"daily.error").exists():
                        daily=None
                    proof={k:daily[k] for k in ("time","last_task","last_field","last_log","water")} if daily else None
                    atomic(ack.with_name("publication"),dict(version=rows[0]["water"],daily=proof,count=len(rows)))
            except Exception as exc:
                errors[name]=str(exc)[:120] if isinstance(exc,RuntimeError) else type(exc).__name__
                print(name,errors[name],flush=True)
        marker=root/(kind+".error")
        if errors:
            atomic(marker,errors)
            raise RuntimeError("Backup failed")
        marker.unlink(missing_ok=True)


def legacy(base=BASE):
    rows=[]
    for f in sorted((base/"ingress").glob("inbox-*.sqlite"),reverse=True):
        if not re.fullmatch(r"inbox-\d{8}T\d{12}\.sqlite",f.name) or f.is_symlink():
            continue
        with ro(f) as db:
            meta=verify(db,"inbox")
        stamp=datetime.strptime(f.stem[6:],FORMAT).replace(tzinfo=UTC)
        rows.append(dict(file=f.name,name="inbox",time=stamp.isoformat(),kind="daily",size=size(f),**meta))
    refs=plan(rows)
    return dict(points=[r|dict(refs=refs[r["file"]]) for r in rows],
                removable=sum(r["size"] for r in rows if not refs[r["file"]]))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["daily","change","legacy"])
    args=parser.parse_args()
    if args.mode=="legacy":
        print(json.dumps(legacy(),indent=2))
    else:
        run(kind=args.mode,apply=Path("/etc/parkbeam-rotation/points").is_file())
