import json
import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse


class Lot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=80)
    address: str = Field(default="", max_length=160)
    capacity: int | None = Field(default=None, ge=1, le=2147483647)
    note: str = Field(default="", max_length=240)
    enabled: bool = False
    version: int = Field(default=0, ge=0)


class Removal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(min_length=1,max_length=64)
    version: int = Field(ge=1)


def stamp():
    return datetime.now(UTC).isoformat(timespec="microseconds")


ACK = Path("/var/lib/parkbeam-backup-ack/version")


def changed(db, at, receipt=ACK):
    """Caller holds BEGIN IMMEDIATE across mutation, audit and version stamp."""
    db.execute("CREATE TABLE IF NOT EXISTS config_revision(id INTEGER PRIMARY KEY,version INTEGER)")
    db.execute("INSERT OR IGNORE INTO config_revision VALUES(1,0)")
    db.execute("UPDATE config_revision SET version=version+1 WHERE id=1")
    version=db.execute("SELECT version FROM config_revision WHERE id=1").fetchone()[0]
    db.execute("CREATE TABLE IF NOT EXISTS pending(version INTEGER PRIMARY KEY,at TEXT NOT NULL)")
    try:
        ack=int(receipt.read_text("ascii"))
    except (ValueError,OSError):
        ack=0
    if 0<ack<version:
        db.execute("DELETE FROM pending WHERE version<=?",(ack,))
    db.execute("INSERT INTO pending VALUES(?,?)",(version,at))
    if "revision" not in {r[1] for r in db.execute("PRAGMA table_info(actions)")}:
        db.execute("ALTER TABLE actions ADD COLUMN revision INTEGER")
    return version


def screen_state(db,key):
    row=db.execute("""SELECT s.id,site,position,note,version,deleted,coalesce(lot,'')
        FROM screens s LEFT JOIN bindings ON screen=id WHERE id=?""",(key,)).fetchone()
    return dict(zip(("id","site","position","note","version","deleted","lot"),row)) if row else None


def audit_screen(db,key,old,at,version,action):
    new=screen_state(db,key)
    db.execute("""INSERT INTO actions(at,actor,lot,action,before,after,revision)
        VALUES(?,'sandbox',?,?,?,?,?)""",(at,new["lot"] or (old or {}).get("lot",""),
        action,json.dumps(old),json.dumps(new),version))


class Catalogue:
    def __init__(self, root):
        self.path = Path(root)/"parking_config.sqlite"
        self.backup = Path(root)/"previous.sqlite"
        self.lock = threading.RLock()
        self.cached = None
        self.degraded = False
        self.read()

    @classmethod
    def initialize(cls,root,names):
        path = Path(root)/"parking_config.sqlite"
        path.touch(mode=0o640,exist_ok=False)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA user_version=1")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS lots(id TEXT PRIMARY KEY,name TEXT NOT NULL,address TEXT,
                capacity INTEGER,note TEXT,enabled INTEGER,version INTEGER,created TEXT,updated TEXT);
            CREATE TABLE IF NOT EXISTS actions(seq INTEGER PRIMARY KEY,at TEXT,actor TEXT,
                lot TEXT,action TEXT,before TEXT,after TEXT);
            CREATE TABLE IF NOT EXISTS bindings(screen TEXT PRIMARY KEY,lot TEXT);
            CREATE TABLE IF NOT EXISTS removed(id TEXT PRIMARY KEY,name TEXT,deleted TEXT);
            """)
            now = stamp()
            for key,name in names.items():
                Lot(id=key,name=name)
                db.execute("INSERT INTO lots VALUES(?,?,?,NULL,?,1,1,?,?)",(key,name,"","",now,now))
                db.execute("INSERT INTO actions(at,actor,lot,action,before,after) VALUES(?,?,?,?,?,?)",
                           (now,"system",key,"迁移","null",json.dumps(dict(name=name,enabled=True))))
            db.commit()
        path.chmod(0o640)
        return cls(root)

    def read(self):
        with self.lock:
            try:
                with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True,timeout=.25)) as db:
                    db.row_factory = sqlite3.Row
                    db.execute("BEGIN")
                    if db.execute("PRAGMA user_version").fetchone()[0]!=1:
                        raise ValueError("configuration schema mismatch")
                    lots = [dict(r) for r in db.execute("""SELECT l.*,
                        (SELECT count(*) FROM bindings b WHERE b.lot=l.id) screens
                        FROM lots l ORDER BY id""")]
                    removed = dict(db.execute("SELECT id,name FROM removed"))
                    if (not lots and not removed) or any(r["enabled"] not in (0,1) for r in lots):
                        raise ValueError("invalid registry")
                    actions = [dict(r) for r in db.execute("SELECT * FROM actions ORDER BY seq DESC LIMIT 100")]
                self.cached = (lots,actions,removed)
                self.degraded = False
            except (sqlite3.Error,ValueError):
                if not self.cached:
                    raise
                self.degraded = True
            return self.cached

    def _backup(self):
        tmp = self.backup.with_suffix(".tmp")
        if tmp.is_symlink() or self.backup.is_symlink():
            raise ValueError("备份路径异常")
        with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(tmp)) as target:
            src.backup(target)
            if target.execute("PRAGMA integrity_check").fetchall()!=[("ok",)] or target.execute("PRAGMA user_version").fetchone()[0]!=1:
                raise ValueError("备份验证失败")
        tmp.chmod(0o600)
        tmp.replace(self.backup)

    def save(self, item):
        with self.lock:
            self.read()
            if self.degraded:
                raise ValueError("配置库暂不可用，当前沿用上一次授权，禁止修改。")
            with closing(sqlite3.connect(self.path.as_uri()+"?mode=rw",uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN IMMEDIATE")
                old = db.execute("SELECT * FROM lots WHERE id=?",(item.id,)).fetchone()
                if isinstance(item,Removal):
                    if not old or old["version"]!=item.version:
                        raise ValueError("记录已更新或已删除，请刷新后重试。")
                    if old["enabled"]:
                        raise ValueError("请先停用接收授权。")
                    self._backup()
                    now = stamp()
                    db.execute("INSERT INTO removed VALUES(?,?,?)",(item.id,old["name"],now))
                    version=changed(db,now)
                    for (key,) in db.execute("SELECT screen FROM bindings WHERE lot=?",(item.id,)).fetchall():
                        before=screen_state(db,key)
                        db.execute("DELETE FROM bindings WHERE screen=?",(key,))
                        db.execute("UPDATE screens SET version=version+1 WHERE id=?",(key,))
                        audit_screen(db,key,before,now,version,"删场解绑")
                    db.execute("DELETE FROM lots WHERE id=?",(item.id,))
                    db.execute("INSERT INTO actions(at,actor,lot,action,before,after) VALUES(?,?,?,?,?,?)",
                               (now,"sandbox",item.id,"删除",json.dumps(dict(old)),"null"))
                    db.execute("UPDATE actions SET revision=? WHERE seq=last_insert_rowid()",(version,))
                    db.commit()
                    self.read()
                    return {"deleted":item.id}
                if db.execute("SELECT 1 FROM removed WHERE id=?",(item.id,)).fetchone():
                    raise ValueError("该编号已删除并保留历史，不能重复使用。")
                if old and not item.version:
                    raise ValueError("停车场编号已存在，请更换编号。")
                if (old and old["version"]!=item.version) or (not old and item.version):
                    raise ValueError("记录已更新或不存在，请刷新后重试。")
                self._backup()
                now = stamp()
                version=changed(db,now)
                if not old:
                    action = "新增并启用" if item.enabled else "新增"
                elif old["enabled"] != item.enabled:
                    action = "启用" if item.enabled else "停用"
                else:
                    action = "编辑"
                db.execute("""INSERT INTO lots VALUES(?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET name=excluded.name,address=excluded.address,
                    capacity=excluded.capacity,note=excluded.note,enabled=excluded.enabled,
                    version=excluded.version,updated=excluded.updated""",
                    (item.id,item.name,item.address,item.capacity,item.note,item.enabled,
                     item.version+1,now,now))
                current = dict(db.execute("SELECT * FROM lots WHERE id=?",(item.id,)).fetchone())
                db.execute("INSERT INTO actions(at,actor,lot,action,before,after) VALUES(?,?,?,?,?,?)",
                           (now,"sandbox",item.id,action,json.dumps(dict(old) if old else None),json.dumps(current)))
                db.execute("UPDATE actions SET revision=? WHERE seq=last_insert_rowid()",(version,))
                db.commit()
            self.read()
            return current


def install(web):
    def require(request: Request):
        if not web.production or not web.active(request):
            raise HTTPException(401)

    private = [Depends(require)]

    @web.app.get("/lots.js")
    def javascript():
        return FileResponse(web.asset("lots.js"),media_type="text/javascript")

    @web.app.get("/demo/lots",dependencies=private)
    def listing(request: Request):
        with web.registry.lock:
            result = web.data(request,page=1,details=False)
            result.update(rows=[],canDelete=True,actions=web.registry.cached[1],
                          backup=web.registry.backup.exists(),fallback=web.registry.degraded)
            return result

    def save(item):
        if not (web.registry.path.parent/"enabled").is_file():
            raise HTTPException(503,"配置维护中，请稍后重试。")
        try:
            return web.registry.save(item)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None
        except (OSError,sqlite3.Error):
            raise HTTPException(503,"备份或配置写入失败，请检查后重试") from None

    @web.app.post("/demo/lots",dependencies=private)
    def create(item:Lot):
        if item.version:
            raise HTTPException(400,"新增记录版本错误")
        return save(item)

    @web.app.post("/demo/lots/{key}",dependencies=private)
    def edit(key:str,item:Lot):
        if not item.version or key!=item.id:
            raise HTTPException(400,"创建后不可变更编号")
        return save(item)

    @web.app.post("/demo/lots/{key}/delete",dependencies=private)
    def remove(key:str,item:Removal):
        if key!=item.id:
            raise HTTPException(400,"确认编号不一致")
        return save(item)

