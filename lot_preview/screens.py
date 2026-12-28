"""Local preview only. No vendor connections or production configuration."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

HERE = Path(__file__).parent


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


def install(app, catalogue, private):
    devices = json.loads((HERE/"screens.json").read_text(encoding="utf8"))
    metadata = {d["id"]:d for d in devices}
    with closing(sqlite3.connect(catalogue.path)) as db, db:
        db.execute("CREATE TABLE screens(id TEXT PRIMARY KEY,site TEXT,position TEXT,note TEXT,version INTEGER,deleted INTEGER DEFAULT 0)")
        db.executemany("INSERT INTO screens VALUES(?,'','','',1,0)", [(d["id"],) for d in devices])
        db.execute("DELETE FROM bindings WHERE screen LIKE 'SIM-%'")

    @app.get("/screens.js")
    def script():
        return FileResponse(HERE/"screens.js", media_type="text/javascript")

    @app.get("/demo/screens", dependencies=private)
    def listing():
        with catalogue.lock, closing(sqlite3.connect(catalogue.path)) as db:
            db.row_factory = sqlite3.Row
            info = {r["id"]:dict(r) for r in db.execute("""
                SELECT s.*,coalesce(b.lot,'') lot FROM screens s
                LEFT JOIN bindings b ON s.id=b.screen WHERE s.deleted=0 ORDER BY s.rowid DESC""")}
            lots = [dict(r) for r in db.execute("SELECT id,name,enabled FROM lots ORDER BY id")]
            return dict(reference=max(d.get("up","") for d in devices), lots=lots, rows=[metadata.get(key,dict(online=None,spec="待核实",model="型号待核实")) | row for key,row in info.items()])

    @app.post("/demo/screens/{key}", dependencies=private)
    def update(key:str, item:Edit):
        with catalogue.lock, closing(sqlite3.connect(catalogue.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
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
        with catalogue.lock, closing(sqlite3.connect(catalogue.path)) as db, db:
            result = db.execute('''INSERT INTO screens VALUES(?,?,?,'',1,0)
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
        with catalogue.lock, closing(sqlite3.connect(catalogue.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM bindings WHERE screen=?", (key,)).fetchone():
                raise HTTPException(409,"请先解除停车场绑定")
            if not db.execute('''UPDATE screens SET deleted=1,version=version+1
                    WHERE id=? AND version=? AND deleted=0''',(key,item.version)).rowcount:
                raise HTTPException(409,"档案已变化，请刷新后重试")
            return {"ok":True}
