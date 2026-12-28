import json
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException, Depends, Request
from datetime import datetime, UTC, timedelta
from contextlib import contextmanager
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

HERE = Path(__file__).parent


def recent_outages(db, now):
    """Latest observed episode intersecting the rolling 30 days, including open ones."""
    low=(now-timedelta(days=30)).isoformat()
    high=now.isoformat(timespec="microseconds")
    rows=db.execute("""SELECT screen,started,ended,gap FROM (
        SELECT screen,started,ended,gap,row_number() OVER
            (PARTITION BY screen ORDER BY started DESC,seq DESC) AS rank
        FROM outages WHERE started<=? AND (ended IS NULL OR ended>=?)
        ) WHERE rank=1""",(high,low))
    return {k:dict(started=start,ended=end,gap=bool(gap)) for k,start,end,gap in rows}


class NewScreen(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^[0-9]{1,20}$")
    site: str = Field(max_length=80)
    position: str = Field(max_length=40)


class DeleteScreen(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    confirm: str
    version: int


class Edit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    site: str = Field(max_length=80)
    position: str = Field(max_length=40)
    note: str = Field(max_length=160)
    lot: str = Field(max_length=64)
    previous: str
    version: int



from screen_poll import DB
from lot_registry import changed, stamp, screen_state, audit_screen

def initialize(db):
    devices=json.loads((HERE/"screen_snapshot.json").read_text(encoding="utf8"))
    if not devices or len({r["id"] for r in devices})!=len(devices):
        raise ValueError("Invalid reference")
    db.execute("BEGIN IMMEDIATE")
    db.execute("CREATE TABLE screens(id TEXT PRIMARY KEY,site TEXT,position TEXT,note TEXT,version INTEGER,deleted INTEGER DEFAULT 0)")
    db.executemany("INSERT INTO screens(id,site,position,note,version) VALUES(?,'','','',1)", [(d["id"],) for d in devices])
    db.commit()


def install(web):
    app,catalogue=web.app,web.registry
    def require(request:Request):
        if not web.production or not web.active(request):
            raise HTTPException(401)
    private=[Depends(require)]
    devices=json.loads((HERE/"screen_snapshot.json").read_text(encoding="utf8"))
    metadata={d["id"]:d for d in devices}

    @contextmanager
    def write(key,action):
        if not (catalogue.path.parent/"enabled").is_file():
            raise HTTPException(503)
        with catalogue.lock, closing(sqlite3.connect(catalogue.path.as_uri()+"?mode=rw",uri=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            catalogue._backup()
            before=screen_state(db,key)
            yield db
            at=stamp()
            audit_screen(db,key,before,at,changed(db,at),action)

    @app.get("/screens.js")
    def script():
        return FileResponse(web.asset("screens.js"), media_type="text/javascript")

    @app.get("/demo/screens", dependencies=private)
    def listing():
        with catalogue.lock, closing(sqlite3.connect(catalogue.path.as_uri()+'?mode=ro',uri=True)) as db:
            db.execute('BEGIN')
            db.row_factory = sqlite3.Row
            info = {r["id"]:dict(r) for r in db.execute("""
                SELECT s.*,coalesce(b.lot,'') lot FROM screens s
                LEFT JOIN bindings b ON s.id=b.screen WHERE s.deleted=0 ORDER BY s.rowid DESC""")}
            lots = [dict(r) for r in db.execute("SELECT id,name,enabled FROM lots ORDER BY id")]
            db.rollback()
            success=failed=alert=None
            unreadable=False
            verified=False
            health=None
            sync_history=[]
            live={}
            recent={}
            now=datetime.now(UTC)
            try:
                with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as data:
                    data.execute("BEGIN")
                    success,failed=data.execute("SELECT success,failed FROM sync").fetchone()
                    verified=bool(data.execute("SELECT 1 FROM trusted WHERE at=?",(success,)).fetchone())
                    alert=data.execute("SELECT first,attempt,auto,reason,stage FROM alert").fetchone()
                    alert=dict(zip(("first","attempt","auto","reason","stage"),alert)) if alert else None
                    if not verified:
                        success=None
                    live={key:(bool(state),since,gap) for key,state,since,gap in data.execute("""
                        SELECT id,online,started,gap FROM status LEFT JOIN outages
                        ON screen=id AND ended IS NULL""")} if verified else {}
                    recent=recent_outages(data,now)
                    entry=data.execute("SELECT info FROM poll_health WHERE id=1").fetchone()
                    health=json.loads(entry[0]) if entry else None
                    sync_history=[dict(zip(("finished","manual","ok","total","online","mode","reason","action"),r))
                                  for r in data.execute("""SELECT finished,manual,ok,total,online,mode,reason,action
                                      FROM sync_history LEFT JOIN poll_notes USING(seq) ORDER BY seq DESC LIMIT 10""")]
            except (sqlite3.Error,TypeError,ValueError):
                unreadable=True
                success=failed=alert=None
                verified=False
                live={}
                sync_history=[]
            for key,row in info.items():
                source=metadata.get(key,dict(spec="待核实",model="型号待核实"))
                row["online"],row["since"],row["gap"]=live.get(key,(None,None,None))
                row["recentOutage"]=recent.get(key) if not unreadable else None
                info[key]=source | row
            return dict(now=now.isoformat(),success=success,failed=failed,sync_history=sync_history,
                        health=health,unreadable=unreadable,verified=verified,alert=alert,reference=max(d.get("up","") for d in devices),lots=lots,rows=list(info.values()))

    @app.get("/demo/outages/{key}", dependencies=private)
    def history(key:str):
        with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory=sqlite3.Row
            return [dict(r) for r in db.execute("SELECT started,ended,gap FROM outages WHERE screen=? ORDER BY seq DESC LIMIT 100",(key,))]

    @app.post("/demo/screen-relogin", dependencies=private)
    def request_relogin():
        (catalogue.path.parent/"relogin-screens").touch()
        return {"ok":True}

    @app.post("/demo/screen-refresh", dependencies=private)
    def request_refresh():
        (catalogue.path.parent/"refresh-screens").touch()
        return {"ok":True}

    @app.post("/demo/screens/{key}", dependencies=private)
    def update(key:str, item:Edit):
        with write(key,"屏幕改绑" if item.previous!=item.lot else "屏幕编辑") as db:
            old = db.execute("SELECT lot FROM bindings WHERE screen=?", (key,)).fetchone()
            if (old[0] if old else "") != item.previous:
                raise HTTPException(409,"绑定已变化，请刷新后重试")
            if item.lot and item.lot != item.previous and not db.execute(
                "SELECT 1 FROM lots WHERE id=? AND enabled=1", (item.lot,)
            ).fetchone():
                raise HTTPException(409,"请重新选择已启用的停车场")
            if not db.execute("""UPDATE screens SET site=?,position=?,note=?,version=version+1
                               WHERE id=? AND version=? AND deleted=0""",
                              (item.site,item.position,item.note,key,item.version)).rowcount:
                raise HTTPException(409,"档案已变化，请刷新后重试")
            if item.previous != item.lot:
                db.execute("DELETE FROM bindings WHERE screen=?", (key,))
                if item.lot:
                    db.execute("INSERT INTO bindings VALUES(?,?)", (key,item.lot))
            return {"ok":True}

    @app.post("/demo/screens", dependencies=private)
    def create(item:NewScreen):
        with write(item.id,'屏幕新增') as db:
            result = db.execute('''INSERT INTO screens(id,site,position,note,version,deleted) VALUES(?,?,?,'',1,0)
                ON CONFLICT(id) DO UPDATE SET deleted=0,version=version+1,
                site=excluded.site,position=excluded.position,note=''
                WHERE deleted=1''', (item.id,item.site,item.position))
            if not result.rowcount:
                raise HTTPException(409,"设备编号已存在")
            return {"ok":True}

    @app.post("/demo/screens/{key}/remove", dependencies=private)
    def remove(key:str,item:DeleteScreen):
        if item.confirm!=key:
            raise HTTPException(400,"输入的设备编号不一致")
        with write(key,'屏幕删除') as db:
            if db.execute("SELECT 1 FROM bindings WHERE screen=?", (key,)).fetchone():
                raise HTTPException(409,"请先解除停车场绑定")
            if not db.execute('''UPDATE screens SET deleted=1,version=version+1
                    WHERE id=? AND version=? AND deleted=0''',(key,item.version)).rowcount:
                raise HTTPException(409,"档案已变化，请刷新后重试")
            return {"ok":True}
