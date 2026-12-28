"""Display parameters and exclusive screen ownership."""
from contextlib import closing
import json
from pathlib import Path
from typing import Literal
from fastapi import HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import Field
from .display import Lab, Style, Strict, PREFIX, Note, blank, virtual_id
from .publish_data import sources
from .registry import stamp

HERE=Path(__file__).parent
class FieldStyle(Style):
    size: int = Field(25,ge=8,le=96)
    decoder: Literal["server","card"] = "card"
    channels: Literal[1,2,3] = 3
    bold: bool = True


DEFAULT=FieldStyle().model_dump()


class Ref(Strict):
    screen: str = Field(pattern=r"^[0-9]{1,20}$")
    revision: int = Field(ge=0)
    binding: int = Field(ge=1)


class Setting(Ref):
    style: FieldStyle
    digits: str = Field(pattern=r"^(0|[1-9][0-9]{0,9})$")


class Copy(Ref):
    style: FieldStyle
    targets: list[Ref] = Field(min_length=1,max_length=100)
    allow_mismatch: bool=False


class DeviceSwitch(Strict):
    enabled: bool
    targets: list[Ref] = Field(min_length=1,max_length=100)


class Template(Strict):
    name: str = Field(min_length=1,max_length=40)
    style: FieldStyle
    tested: bool=False


class TemplateId(Strict):
    id: int=Field(gt=0)


def effective_profile(t,p):
    if p.get("sendLife")!=t["life"]:
        # Preserve settings and audit history, never inherit consent.
        p.update(sendEnabled=False,delivered=None,failedTarget=None)
    return p


def check(ref,targets,db):
    t=targets.get(ref.screen)
    row=db.execute("SELECT data FROM profiles WHERE screen=?",(virtual_id(ref.screen),)).fetchone()
    p=json.loads(row[0]) if row else blank()
    if not t or t["binding"]!=ref.binding or p["revision"]!=ref.revision:
        raise HTTPException(409,ref.screen+" 档案或参数已变化，整批未保存，请刷新核对")
    return effective_profile(t,p)


class FieldLab(Lab):
    def __init__(self,catalogue,path,secondary=False):
        if secondary:
            if not path.is_file():
                raise RuntimeError("Primary publishing service must be initialized first")
            self.catalogue,self.path,self.lock=catalogue,path,catalogue.lock
            return
        super().__init__(catalogue,path)
        with closing(self.connect()) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS field_log(
                seq INTEGER PRIMARY KEY,at TEXT,actor TEXT,screen TEXT,action TEXT,source TEXT,prior TEXT)""")

            db.execute("""CREATE TABLE IF NOT EXISTS display_templates(
                id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                style TEXT NOT NULL,tested INTEGER NOT NULL,created TEXT NOT NULL)""")
            # Only durable operator changes need a version point. Ordinary
            # dispatches and acknowledgements are covered by the daily copy.
            db.executescript("""
                CREATE TABLE IF NOT EXISTS publication_changes(
                    revision INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL);
            """)
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO publication_changes(at) SELECT ? WHERE NOT EXISTS (SELECT 1 FROM publication_changes)",(stamp(),))
            for name,event in [
                ("setting","AFTER INSERT ON field_log WHEN NEW.action!='preview'"),
                ("template","AFTER INSERT ON display_templates"),
                ("remove_template","AFTER DELETE ON display_templates"),
                ("note","AFTER UPDATE OF note ON tasks WHEN OLD.note IS NOT NEW.note")]:
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS version_{name} {event}
                    BEGIN INSERT INTO publication_changes(at)
                    VALUES(strftime('%Y-%m-%dT%H:%M:%f000+00:00','now')); END""")
            db.execute("DROP INDEX IF EXISTS one_pending")
            db.execute("""CREATE UNIQUE INDEX one_pending ON tasks(screen)
                WHERE finished IS NULL AND result IN ('waiting','unknown','timeout','invalid')""")

    def switch_devices(self,item):
        if self.publisher.observer:
            raise HTTPException(403,"请在 HTTPS 管理入口调整发送开关")
        with self.publisher.gate:
            if not item.enabled:
                self.publisher.drain_wire({r.screen for r in item.targets})
            return self._switch_devices(item)

    def _switch_devices(self,item):
        with self.lock,closing(self.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            targets,_=self.sources()
            seen=set()
            count=0
            changed=[]
            for ref in item.targets:
                if ref.screen in seen:
                    raise HTTPException(422,"不能重复选择同一设备")
                seen.add(ref.screen)
                p=check(ref,targets,db)
                if bool(p.get("sendEnabled"))==item.enabled:
                    continue
                p.pop("applyRequest",None)
                p["sendLife"]=targets[ref.screen]["life"]
                p["sendEnabled"]=item.enabled
                if item.enabled:
                    p["refreshReason"]="单屏重新开启"
                self.persist(db,ref.screen,p,"device-on" if item.enabled else "device-off")
                changed.append(ref.screen)
                count+=1
            if changed:
                db.commit()
                for key in changed:
                    self.publisher.tickets.pop(key,None)
                    epochs=self.publisher.device_epoch
                    epochs[key]=epochs.get(key,0)+1
        self.publisher.wake.set()
        return dict(count=count)

    def templates(self):
        with closing(self.connect()) as db:
            return [dict(id=i,name=n,style=json.loads(s),tested=bool(t),created=at)
                    for i,n,s,t,at in db.execute("SELECT * FROM display_templates ORDER BY id DESC")]

    def save_template(self,item):
        name=item.name.strip()
        if not name or not name.isprintable():
            raise HTTPException(422,"请填写有效模板名")
        with self.lock,closing(self.connect()) as db,db:
            row=db.execute("INSERT OR IGNORE INTO display_templates(name,style,tested,created) VALUES(?,?,?,?)",
                           (name,item.style.model_dump_json(),item.tested,stamp()))
            if not row.rowcount:
                raise HTTPException(409,"已有同名模板，请使用其他名称")
            return dict(id=row.lastrowid)

    def sources(self,only=None):
        return sources(self.catalogue,only)

    def state(self,only=None,history=True):
        with self.lock,closing(self.connect()) as db:
            targets,lots=self.sources(only)
            db.execute("BEGIN")
            saved={r["screen"]:json.loads(r["data"]) for r in db.execute(
                "SELECT * FROM profiles"+(" WHERE screen=?" if only else ""),(virtual_id(only),) if only else ())}
            for k,t in targets.items():
                p=saved.get(virtual_id(k),blank())
                # Obsolete permission flags never affect current devices or API output.
                for name in ("grant","grantLife","grantAt"):
                    p.pop(name,None)
                t["profile"]=p
                if history and virtual_id(k) in saved:
                    for field,origin,success in [("lastAuto","auto",False),("lastSuccess","auto",True),("lastTest","test",False)]:
                        row=db.execute("""SELECT id,at,finished,digits,result,version,lot,
                            json_extract(config,'$.life') life,json_extract(config,'$.apply') applied
                            FROM tasks WHERE screen=? AND origin=?"""+
                            (" AND result='success'" if success else "")+" ORDER BY id DESC LIMIT 1",
                            (virtual_id(k),origin)).fetchone()
                        if row and row["life"]==t["life"]:
                            t[field]=dict(row)
                t["occupied"]=bool(p["hold"] or p["pending"])
                t["owner"]="回执待核" if p["pending"] else "测试占用" if p["hold"] else "停车场绑定" if t["lot"] else "空闲"
                t["link"]="已锁定，禁止联动" if t["occupied"] else "已绑定 · 发布未开放" if t["lot"] else "未绑定"
            return self.publisher.decorate(dict(at=stamp(),targets=targets,lots=lots,defaults=DEFAULT))

    def persist(self,db,number,p,action,source=None):
        key=virtual_id(number)
        if action in ("save","copy","reserve"):
            p.pop("applyRequest",None)
        db.execute("""INSERT INTO field_log(at,actor,screen,action,source,prior)
            VALUES(?,'sandbox',?,?,?,(SELECT data FROM profiles WHERE screen=?))""",
            (stamp(),number,action,source,key))
        self.save(db,key,p)

    def update(self,item,action):
        with self.lock,closing(self.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            targets,_=self.sources()
            p=check(item,targets,db)
            if p["pending"]:
                raise HTTPException(409,"存在未核实回执，禁止切换或覆盖")
            if action=="reserve":
                if p["hold"]: raise HTTPException(409,"该屏已占用")
                p.update(hold=True,heldAt=stamp(),heldBy="sandbox",baseline=p["shown"],baselineStyle=p.get("shownStyle"))
            elif action=="release":
                if not p["hold"]: raise HTTPException(409,"该屏未占用")
                p["refreshReason"]="结束测试"
                p.update(hold=False,heldAt=None,heldBy=None,shown=p.pop("baseline",p["shown"]),
                         shownStyle=p.pop("baselineStyle",p["shownStyle"]))
            elif action=="copy":
                seen={item.screen}
                for ref in item.targets:
                    if ref.screen in seen: raise HTTPException(422,"不能选择来源屏或重复目标")
                    seen.add(ref.screen)
                    dest=check(ref,targets,db)
                    if dest["hold"] or dest["pending"]:
                        raise HTTPException(409,ref.screen+" 已占用，整批未保存")
                    spec=targets[ref.screen]["spec"]
                    if not item.allow_mismatch and (spec!=targets[item.screen]["spec"] or
                            not spec.startswith(f"{item.style.width}×{item.style.height} ")):
                        raise HTTPException(409,"存在异规格或未知规格目标，请确认后重试")
                    dest.update(template=item.style.model_dump(),version=dest["version"]+1)
                    self.persist(db,ref.screen,dest,"copy",item.screen)
                return dict(count=len(item.targets))
            else:
                if not item.style.fits(item.digits):
                    raise HTTPException(422,"数字超出当前分区，请调整字号或分区")
                if action=="save":
                    p.update(template=item.style.model_dump(),version=p["version"]+1)
                elif action=="preview":
                    p.update(shown=item.digits,shownStyle=item.style.model_dump())
                else:
                    raise HTTPException(404)
            self.persist(db,item.screen,p,action)
            return dict(revision=p["revision"])

    def busy(self,number):
        with self.lock,closing(self.connect()) as db:
            row=db.execute("SELECT data FROM profiles WHERE screen=?",(virtual_id(number),)).fetchone()
            if not row: return False
            p=json.loads(row[0])
            return p["hold"] or bool(p["pending"])


def install(app,catalogue,private,path,secondary=False):
    lab=FieldLab(catalogue,path,secondary)

    @app.get("/field.js")
    def script():
        return FileResponse(HERE/"field.js",media_type="text/javascript")

    @app.get("/display.css")
    def css():
        return FileResponse(HERE/"display.css",media_type="text/css")

    @app.get(PREFIX+"/state",dependencies=private)
    def state():
        return lab.state()

    @app.get(PREFIX+"/records",dependencies=private)
    def records(screen:str="",origin:str="",result:str="",lot:str="",task:int=0,
                page:int=Query(1,ge=1,le=100000),start:str="",end:str=""):
        result=lab.records(virtual_id(screen) if screen else "",origin,result,lot,task,page,start,end)
        with closing(lab.connect()) as db:
            ids=[r["id"] for r in result["rows"]]
            receipts=dict(db.execute("SELECT task,sno FROM delivery WHERE task IN ("+
                          ",".join("?" for _ in ids)+")",ids)) if ids else {}
            for row in result["rows"]:
                row["screen"]=row["screen"].removeprefix("SIM-")
                row["sno"]=receipts.get(row["id"])
                row["field"]=row["id"] in receipts
                if lab.publisher.observer:
                    for part in ("response","receipt"):
                        meta=row["config"].get(part)
                        if isinstance(meta,dict) and "body" in meta:
                            meta["body"]='{"提示":"请在 HTTPS 管理入口查看设备服务商原文"}'
                            meta["filtered"]=True
        return result

    @app.post(PREFIX+"/devices",dependencies=private)
    def devices(item:DeviceSwitch):
        return lab.switch_devices(item)

    @app.get(PREFIX+"/templates",dependencies=private)
    def templates():
        return lab.templates()

    @app.post(PREFIX+"/templates",dependencies=private)
    def save_template(item:Template):
        return lab.save_template(item)

    @app.post(PREFIX+"/templates/remove",dependencies=private)
    def remove_template(item:TemplateId):
        with lab.lock,closing(lab.connect()) as db,db:
            if not db.execute("DELETE FROM display_templates WHERE id=?",(item.id,)).rowcount:
                raise HTTPException(404,"模板已删除")
        return {"ok":True}

    @app.post(PREFIX+"/note",dependencies=private)
    def note(item:Note):
        with lab.lock,closing(lab.connect()) as db,db:
            if not db.execute("UPDATE tasks SET note=? WHERE id=?",(item.note,item.task)).rowcount:
                raise HTTPException(404)
        return {"ok":True}

    @app.post(PREFIX+"/copy",dependencies=private)
    def copy(item:Copy):
        return lab.update(item,"copy")

    @app.post(PREFIX+"/settings/{action}",dependencies=private)
    def change(action:Literal["save","preview"],item:Setting):
        return lab.update(item,action)

    @app.post(PREFIX+"/lock/{action}",dependencies=private)
    def lock(action:Literal["reserve","release"],item:Ref):
        return lab.update(item,action)
    return lab
