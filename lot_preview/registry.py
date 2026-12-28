"""Local-only lot catalogue. Uses no configured production paths or network clients."""
import json
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from receive_web import query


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


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    status: str = Field(pattern=r"^(OPEN|CLOSED|UNKNOWN)$")
    spaces: StrictInt | None = Field(ge=0,le=2147483647)


def stamp():
    return datetime.now(UTC).isoformat(timespec="microseconds")


class Catalogue:
    def __init__(self, root):
        self.path = Path(root)/"parking_config.sqlite"
        self.events = Path(root)/"local_samples.sqlite"
        self.backup = Path(root)/"previous.sqlite"
        self.lock = threading.RLock()
        self.cached = None
        self.degraded = False
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS lots(id TEXT PRIMARY KEY,name TEXT NOT NULL,address TEXT,
                capacity INTEGER,note TEXT,enabled INTEGER,version INTEGER,created TEXT,updated TEXT);
            CREATE TABLE IF NOT EXISTS actions(seq INTEGER PRIMARY KEY,at TEXT,actor TEXT,
                lot TEXT,action TEXT,before TEXT,after TEXT);
            CREATE TABLE IF NOT EXISTS bindings(screen TEXT PRIMARY KEY,lot TEXT);
            CREATE TABLE IF NOT EXISTS removed(id TEXT PRIMARY KEY,name TEXT,deleted TEXT);
            """)
            if not db.execute("SELECT 1 FROM lots UNION ALL SELECT 1 FROM removed").fetchone():
                now = stamp()
                for key,name,address,cap,enabled,count in [
                    ("A01","示例车场甲","A 区",210,1,3),
                    ("A02","示例车场乙","B 区",180,1,2),
                    ("D01","示例车场丙","C 区",95,1,1),
                    ("D02","示例车场丁","D 区",220,1,0),
                    ("D03","示例车场戊","",None,0,0)]:
                    db.execute("INSERT INTO lots VALUES(?,?,?,?,?,?,1,?,?)",
                               (key,name,address,cap,"本地示例",enabled,now,now))
                    db.executemany("INSERT INTO bindings VALUES(?,?)",
                                   [(f"SIM-{key}-{n}",key) for n in range(count)])
                db.commit()
        with closing(sqlite3.connect(self.events)) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS samples(id TEXT PRIMARY KEY,lot TEXT,observed TEXT,
                body TEXT,received TEXT,outcome TEXT);
            CREATE VIEW IF NOT EXISTS production_events AS SELECT rowid AS rowid,* FROM samples;
            CREATE TABLE IF NOT EXISTS latest(lot TEXT PRIMARY KEY,observed TEXT,id TEXT);
            CREATE TABLE IF NOT EXISTS errors(seq INTEGER PRIMARY KEY,received TEXT,lot TEXT,
                code TEXT,status INTEGER,reason TEXT,body TEXT);
            """)
            if not db.execute("SELECT 1 FROM samples").fetchone():
                for n,(key,spaces) in enumerate([("A01",124),("A02",49),("D01",5),
                                                 ("D02",None),("D01",0),("A02",52),("A01",126)]):
                    self._record(db,key,"OPEN" if spaces is not None else "CLOSED",spaces,
                                 datetime.now(UTC)-timedelta(minutes=32-n*5))
                db.commit()
        self.read()

    def read(self):
        with self.lock:
            try:
                with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True,timeout=.25)) as db:
                    db.row_factory = sqlite3.Row
                    db.execute("BEGIN")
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
        with closing(sqlite3.connect(self.path)) as src, closing(sqlite3.connect(tmp)) as target:
            src.backup(target)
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
                    db.execute("DELETE FROM bindings WHERE lot=?",(item.id,))
                    db.execute("DELETE FROM lots WHERE id=?",(item.id,))
                    db.execute("INSERT INTO actions(at,actor,lot,action,before,after) VALUES(?,?,?,?,?,?)",
                               (now,"sandbox",item.id,"删除",json.dumps(dict(old)),"null"))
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
                db.commit()
            self.read()
            return current

    @staticmethod
    def _record(db,key,status,spaces,when):
        observed = (when-timedelta(seconds=1)).isoformat(timespec="microseconds")
        uid = "LOCAL_"+uuid.uuid4().hex
        body = dict(sampleRef=uid,siteRef=key,status=status,freeCount=spaces,sampleTime=observed)
        db.execute("INSERT INTO samples VALUES(?,?,?,?,?,?)",
                   (uid,key,observed,json.dumps(body),when.isoformat(timespec="microseconds"),"ACCEPTED"))
        db.execute("INSERT OR REPLACE INTO latest VALUES(?,?,?)",(key,observed,uid))

    def simulate(self, sample):
        with self.lock, closing(sqlite3.connect(self.events)) as db:
            allowed = any(r["id"]==sample.id and r["enabled"] for r in self.read()[0])
            if not allowed:
                code,status,reason = "LOT_DENIED",403,"停车场编号未授权"
            elif (sample.status=="OPEN")!=(sample.spaces is not None):
                code,status,reason = "INVALID_SPACES",422,"余位与运营状态不匹配"
            else:
                self._record(db,sample.id,sample.status,sample.spaces,datetime.now(UTC))
                db.commit()
                return 200,"ACCEPTED"
            db.execute("INSERT INTO errors(received,lot,code,status,reason,body) VALUES(?,?,?,?,?,?)",
                       (stamp(),sample.id,code,status,reason,sample.model_dump_json()))
            db.execute("DELETE FROM errors WHERE seq<=(SELECT max(seq)-100 FROM errors)")
            db.commit()
            return status,code

    def overview(self,lot="",result="",start="",end="",page=1,management=False):
        with self.lock, closing(sqlite3.connect(self.events)) as db:
            lots,actions,removed = self.read()
            data = query(db,datetime.now(UTC),lot,result,start,end,page)
            data["lots"] = {r["id"]:r["name"] for r in lots}
            data["current"] = {k:v for k,v in data["current"].items() if k in data["lots"]}
            data["removed"] = {k:v+"（已删除）" for k,v in removed.items()}
            data["registry"] = lots
            data["fallback"] = self.degraded
            if management:
                data["canDelete"] = True
                data["actions"] = actions
                data["backup"] = self.backup.exists()
                data["rows"] = []
            return data
