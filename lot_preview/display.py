"""Local display laboratory. No vendor client, credentials or outbound routes."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from typing import Literal

from fastapi import HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .registry import stamp

HERE = Path(__file__).parent
PREFIX = "/demo/panels"
SCREENS = json.loads((HERE/"screens.json").read_text(encoding="utf8"))
ARCHIVE = {r["id"]:r for r in SCREENS}
PENDING = ("waiting", "unknown", "timeout", "invalid")
Result = Literal["success","offline","waiting","unknown","timeout","late","invalid"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Style(Strict):
    width: int = Field(48,ge=8,le=256)
    height: int = Field(32,ge=8,le=128)
    x: int = Field(0,ge=0,le=255)
    y: int = Field(0,ge=0,le=127)
    w: int = Field(48,ge=1,le=256)
    h: int = Field(32,ge=1,le=128)
    size: int = Field(20,ge=8,le=96)
    color: Literal[255,65280,65535,16711680,16711935,16776960,16777215] = 65280
    channels: Literal[1,2,3] = 2
    kind: Literal["raster","text"] = "raster"
    font: Literal["微软雅黑","宋体","黑体","楷体","幼圆","隶书","华文琥珀"] = "微软雅黑"
    bold: bool = False
    horizontal: Literal["left","center","right"] = "center"
    vertical: Literal["top","center","bottom"] = "center"
    generation: Literal["GEN_B","GEN_A"] = "GEN_B"
    mode: Literal["program","refresh"] = "program"
    program: int = Field(1,ge=1,le=255)
    region: int = Field(1,ge=1,le=255)
    decoder: Literal["server","card"] = "server"
    pad: bool = False

    @model_validator(mode="after")
    def layout(self):
        if self.x+self.w>self.width or self.y+self.h>self.height:
            raise ValueError("分区超出画布，请调整起点或区域大小")
        if self.kind=="text" and (self.size not in (16,24,32) or self.bold or self.decoder!="server" or self.font!="微软雅黑"):
            raise ValueError("普通文本仅模拟 16、24、32 点，不能指定字幕字体、解码或加粗")
        four = self.generation=="GEN_A" and self.mode=="refresh"
        if four and self.kind!="text":
            raise ValueError("示例 A刷新仅模拟普通文本")
        if self.pad and not four:
            raise ValueError("补位只适用于示例 A实时刷新")
        if self.generation=="GEN_A" and self.kind=="text" and (self.horizontal!="left" or self.vertical!="top"):
            raise ValueError("示例 A文本按左上定位模拟")
        return self

    def extent(self,text):
        cell = (self.size+1)//2 if self.kind=="text" else (self.size*3+4)//5 + int(self.bold)
        return cell*len(text), self.size

    def fits(self,text):
        width,height = self.extent(text)
        return width<=self.w and height<=self.h


class Target(Strict):
    screen: str = Field(pattern=r"^SIM-[A-Z0-9-]{1,24}$")
    revision: int = Field(ge=0)
    binding: int = Field(ge=0)


class Trial(Target):
    title: str = Field(min_length=1,max_length=48)
    digits: str = Field(pattern=r"^(0|[1-9][0-9]{0,9})$")
    style: Style
    outcome: Result = "success"
    nonce: str = Field(pattern=r"^[a-zA-Z0-9-]{12,64}$")


class Control(Target):
    action: Literal["enable","pause","sync","restore","resolve","reject","down","up","stale","fresh"]
    task: int = Field(default=0,ge=0)


class Note(Strict):
    task: int = Field(gt=0)
    note: str = Field(max_length=240)


def virtual_id(key):
    return "SIM-"+key


def blank():
    return dict(revision=0, template=None, version=0, enabled=False, hold=False, pending=0,
                last=None, shown=None, shownStyle=None, link="online", reason="", binding=None, draft=None)


class Lab:
    def __init__(self,catalogue,path):
        self.catalogue = catalogue
        self.path = path
        self.lock = catalogue.lock
        with closing(self.connect()) as db,db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS profiles(screen TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks(
              id INTEGER PRIMARY KEY AUTOINCREMENT, nonce TEXT UNIQUE, at TEXT, screen TEXT,
              lot TEXT, origin TEXT, digits TEXT, result TEXT, config TEXT, note TEXT DEFAULT '',
              finished TEXT, initial TEXT, version INTEGER, actor TEXT DEFAULT 'sandbox');
            CREATE INDEX IF NOT EXISTS task_filter ON tasks(origin,screen,id);
            CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON tasks(screen)
              WHERE result IN ('waiting','unknown','timeout','invalid');
            """)
            # Bindings in the parent preview are temporary. Never resume a prior run automatically.
            for r in db.execute("SELECT * FROM profiles").fetchall():
                p=json.loads(r["data"])
                p.update(enabled=False,last=None,binding=None,link="online",reason="重启后联动已暂停")
                self.save(db,r["screen"],p)

    def connect(self):
        db=sqlite3.connect(self.path,timeout=2)
        db.row_factory=sqlite3.Row
        return db

    def sources(self):
        targets={}
        for letter,lot,spec in (("A","A01","48×32 双色"),("B","A01","64×32 单绿"),("C","A02","64×64 全彩")):
            targets["SIM-"+letter]=dict(label="虚拟屏 "+letter,lot=lot,spec=spec,binding=1,offline=False)
        with closing(sqlite3.connect(self.catalogue.path.as_uri()+"?mode=ro",uri=True)) as db:
            if hasattr(self.catalogue,"simulation_status"):
                db.execute("ATTACH DATABASE ? AS local_status",(self.catalogue.simulation_status.as_uri()+"?mode=ro",))
            lots={key:dict(name=name,enabled=bool(on),capacity=cap) for key,name,on,cap in
                  db.execute("SELECT id,name,enabled,capacity FROM lots")}
            for key,site,pos,version,lot,down in db.execute("""
                SELECT s.id,s.site,s.position,s.version,coalesce(b.lot,''),
                  EXISTS(SELECT 1 FROM outages WHERE screen=s.id AND ended IS NULL)
                FROM screens s LEFT JOIN bindings b ON b.screen=s.id WHERE s.deleted=0 ORDER BY s.id"""):
                targets[virtual_id(key)]=dict(label="档案副本 "+key+" "+site+" "+pos,lot=lot,
                    spec=ARCHIVE.get(key,{}).get("spec","待核实"),binding=version,offline=bool(down))
        with closing(sqlite3.connect(self.catalogue.events.as_uri()+"?mode=ro",uri=True)) as db:
            source="current_values" if hasattr(self.catalogue,"simulation_status") else "samples"
            for key,body in db.execute(f"""SELECT l.lot,s.body FROM latest l JOIN {source} s
                    ON s.id=l.id AND s.lot=l.lot AND l.observed=s.observed WHERE s.outcome='ACCEPTED'"""):
                sample=json.loads(body)
                if key in lots and sample.get("siteRef")==key:
                    lots[key].update(status=sample["status"],spaces=sample["freeCount"])
        return targets,lots

    @staticmethod
    def save(db,key,p):
        p["revision"]+=1
        db.execute("INSERT OR REPLACE INTO profiles VALUES(?,?)",(key,json.dumps(p)))

    @staticmethod
    def add(db,key,target,p,origin,digits,config,result="success",nonce=None):
        now=stamp()
        cur=db.execute("""INSERT INTO tasks(nonce,at,screen,lot,origin,digits,result,config,finished,initial,version)
              VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(nonce,now,key,target["lot"],origin,digits,result,
              json.dumps(config),None if result in PENDING else stamp(),result,p["version"]))
        if result in PENDING:
            p["pending"]=cur.lastrowid
        if result=="success":
            p["shown"]=digits
            p["shownStyle"]=config.get("style")
        return cur.lastrowid

    @staticmethod
    def guard(p,t,lot):
        if p["hold"] or p["pending"]: return "测试接管中"
        if t["offline"] or p["link"]!="online": return "离线或状态未知"
        if not p["enabled"]: return "联动未启用"
        if p["binding"]!=[t["binding"],t["lot"]]: return "绑定或档案已变化，请重新启用"
        if not lot or not lot["enabled"]: return "未绑定或停车场停用"
        if lot.get("status")!="OPEN": return "停车场关闭或余位未知"
        n=lot.get("spaces")
        if type(n)!=int or n<0 or (lot["capacity"] is not None and n>lot["capacity"]):
            return "余位超出有效范围"
        if not Style(**p["template"]).fits(str(n)): return "余位超出显示区域"
        return ""

    def evaluate(self,db,key,p,t,lot):
        reason=self.guard(p,t,lot)
        p["reason"]=reason
        if reason: return None
        digits=str(lot["spaces"])
        fingerprint=[t["lot"],t["binding"],p["version"],digits]
        if p["last"]==fingerprint and p["shown"]==digits: return None
        task=self.add(db,key,t,p,"auto",digits,dict(style=p["template"],title="余位联动"))
        p["last"]=fingerprint
        return task

    def reconnected(self,screen):
        key=virtual_id(screen)
        with self.lock,closing(self.connect()) as db,db:
            row=db.execute("SELECT data FROM profiles WHERE screen=?",(key,)).fetchone()
            if not row:
                return
            p=json.loads(row[0])
            targets,lots=self.sources()
            if p["enabled"] and key in targets:
                t=targets[key]
                self.evaluate(db,key,p,t,lots.get(t["lot"]))
                self.save(db,key,p)

    def changed(self,lot):
        with self.lock,closing(self.connect()) as db,db:
            targets,lots=self.sources()
            for row in db.execute("SELECT * FROM profiles").fetchall():
                key=row["screen"]
                t=targets.get(key)
                p=json.loads(row["data"])
                if not t or t["lot"]!=lot or not p["enabled"]: continue
                before=p["reason"]
                if self.evaluate(db,key,p,t,lots.get(lot)) or p["reason"]!=before:
                    self.save(db,key,p)

    def state(self):
        with self.lock,closing(self.connect()) as db:
            targets,lots=self.sources()
            profiles={r["screen"]:json.loads(r["data"]) for r in db.execute("SELECT * FROM profiles")}
            for key,p in profiles.items():
                if key not in targets and (p["hold"] or p["pending"]):
                    targets[key]=dict(label="已移除的虚拟副本",lot="",spec="待核实",offline=True,binding=0)
            for key,t in targets.items():
                p=profiles.get(key,blank())
                t["profile"]=p
                t["blocked"]=self.guard(p,t,lots.get(t["lot"]))
            stats=dict(db.execute("SELECT result,count(*) FROM tasks GROUP BY result"))
            last=db.execute("SELECT max(finished) FROM tasks WHERE result='success'").fetchone()[0]
            return dict(at=stamp(),targets=targets,lots=lots,stats=stats,last=last,defaults=Style().model_dump())

    def apply(self,item,operation):
        with self.lock,closing(self.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if operation=="trial":
                old=db.execute("SELECT id,config,result FROM tasks WHERE nonce=?",(item.nonce,)).fetchone()
                if old:
                    if json.loads(old["config"])!=item.model_dump(exclude={"nonce"}):
                        raise HTTPException(409,"请求编号与已有试验冲突")
                    return dict(task=old["id"],duplicate=True,result=old["result"])
            targets,lots=self.sources()
            key=item.screen
            rec=db.execute("SELECT data FROM profiles WHERE screen=?",(key,)).fetchone()
            p=json.loads(rec[0]) if rec else blank()
            t=targets.get(key)
            if not t and p["hold"] and isinstance(item,Control) and item.action in ("resolve","reject","restore"):
                t=dict(lot="",binding=0,offline=True)
            if not t: raise HTTPException(404,"虚拟屏不存在")
            if (p["revision"],t["binding"])!=(item.revision,item.binding):
                raise HTTPException(409,"档案或参数已变化，请刷新后重新确认")
            task=None
            if isinstance(item,Trial):
                result=None
                cfg=item.model_dump(exclude={"nonce"})
                if not item.title.strip(): raise HTTPException(422,"试验名称不能为空")
                if operation!="draft" and not item.style.fits(item.digits):
                    raise HTTPException(422,"数字超出分区，请减小字号或扩大分区")
                if operation=="check":
                    return dict(digits=item.digits,extent=item.style.extent(item.digits))
                if operation=="draft":
                    p["draft"]=cfg
                elif operation=="template":
                    if p["hold"]: raise HTTPException(409,"请先结束测试并恢复")
                    p.update(template=cfg["style"],version=p["version"]+1,enabled=False,last=None)
                else:
                    if p["pending"]: raise HTTPException(409,"请先处理未决试验")
                    if not p["hold"]:
                        p["baseline"]=p["shown"]
                        p["baselineStyle"]=p.get("shownStyle")
                    p["hold"]=True
                    result="offline" if t["offline"] or p["link"]=="offline" else item.outcome
                    if p["link"]=="unknown": raise HTTPException(409,"状态不可信，请先恢复模拟状态")
                    task=self.add(db,key,t,p,"test",item.digits,cfg,result,item.nonce)
            else:
                action=item.action
                if action in ("resolve","reject"):
                    if not p["pending"] or item.task!=p["pending"]:
                        raise HTTPException(409,"回执已处理或不匹配")
                    result="success" if action=="resolve" else "offline"
                    row=db.execute("SELECT digits,config FROM tasks WHERE id=? AND screen=?",(item.task,key)).fetchone()
                    db.execute("UPDATE tasks SET result=?,finished=? WHERE id=?",(result,stamp(),item.task))
                    if result=="success":
                        p["shown"]=row[0]
                        p["shownStyle"]=json.loads(row[1])["style"]
                    p["pending"]=0
                elif action=="restore":
                    if p["pending"] or not p["hold"]: raise HTTPException(409,"待核实任务须先处理")
                    if t["binding"] and (t["offline"] or p["link"]!="online"):
                        raise HTTPException(409,"请先恢复虚拟屏在线状态")
                    p.update(hold=False,shown=p.pop("baseline"))
                    self.add(db,key,t,p,"restore",p["shown"],dict(title="恢复测试前画面",style=p.pop("baselineStyle",None)))
                elif action=="enable":
                    if not p["template"] or not t["lot"] or p["hold"]:
                        raise HTTPException(409,"请先绑定、结束测试并保存模板")
                    p.update(enabled=True,binding=[t["binding"],t["lot"]])
                elif action=="pause": p["enabled"]=False
                elif action in ("up","down","fresh","stale"):
                    p["link"]={"up":"online","down":"offline","fresh":"online","stale":"unknown"}[action]
                if action in ("sync","restore","up","fresh","enable"):
                    task=self.evaluate(db,key,p,t,lots.get(t["lot"]))
            self.save(db,key,p)
            return dict(task=task,revision=p["revision"],result=result if operation=="trial" else None)

    def records(self,screen="",origin="",result="",lot="",task=0,page=1,start="",end=""):
        clauses=[]
        args=[]
        for k,v in (("screen",screen),("origin",origin),("result",result),("lot",lot),("id",task)):
            if v:
                clauses.append(k+"=?")
                args.append(v)
        for op,v in ((">=",start),("<=",end)):
            if v:
                clauses.append("at"+op+"?")
                args.append(v)
        where=" WHERE "+" AND ".join(clauses) if clauses else ""
        with closing(self.connect()) as db:
            n=db.execute("SELECT count(*) FROM tasks"+where,args).fetchone()[0]
            rows=[dict(r)|dict(config=json.loads(r["config"])) for r in db.execute(
                "SELECT * FROM tasks"+where+" ORDER BY id DESC LIMIT 10 OFFSET ?",[*args,(page-1)*10])]
            for r in rows: r.pop("nonce")
            return dict(total=n,rows=rows,page=page)


def install(app,catalogue,private,path):
    lab=Lab(catalogue,path)

    @app.get("/display.js")
    def script():
        return FileResponse(HERE/"display.js",media_type="text/javascript")

    @app.get("/display.css")
    def css():
        return FileResponse(HERE/"display.css",media_type="text/css")

    @app.get(PREFIX+"/state",dependencies=private)
    def state():
        return lab.state()

    @app.get(PREFIX+"/records",dependencies=private)
    def records(screen:str="",origin:str="",result:str="",lot:str="",task:int=0,
                page:int=Query(1,ge=1,le=100000),start:str="",end:str=""):
        return lab.records(screen,origin,result,lot,task,page,start,end)

    @app.post(PREFIX+"/control",dependencies=private)
    def control(item:Control):
        return lab.apply(item,"control")

    @app.post(PREFIX+"/note",dependencies=private)
    def note(item:Note):
        with lab.lock,closing(lab.connect()) as db,db:
            if not db.execute("UPDATE tasks SET note=? WHERE id=? AND origin='test'",(item.note,item.task)).rowcount:
                raise HTTPException(404)
        return {"ok":True}

    def register(operation):
        @app.post(PREFIX+"/"+operation,dependencies=private)
        def submit(item:Trial):
            return lab.apply(item,operation)
    for op in ("trial","template","draft","check"):
        register(op)
    return lab
