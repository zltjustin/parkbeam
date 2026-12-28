from pathlib import Path
import threading
import sqlite3
from contextlib import closing
from contextlib import asynccontextmanager

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import Field
import lot_registry
import screen_registry
from .field import install, PREFIX, Setting, Strict, Ref, FieldStyle
from .publish_data import first_install
from .publisher import Publisher
from .publish_data import readonly
from .publish_monitor import BEIJING
from datetime import datetime, timedelta, UTC


def dashboard_summary(events, tasks, now):
    # The current Beijing hour is partial. Use indexed UTC ranges for both sources.
    start=now.replace(minute=0,second=0,microsecond=0)-timedelta(hours=23)
    bounds=(start.isoformat(timespec="microseconds"),now.isoformat(timespec="microseconds"))
    hours=[(start+timedelta(hours=i)).astimezone(BEIJING) for i in range(24)]
    bins={h.strftime("%Y-%m-%d %H"):dict(hour=h.strftime("%H"),received=0,sent=0) for h in hours}
    with readonly(events) as db:
        db.execute("BEGIN")
        for key,count in db.execute("""SELECT strftime('%Y-%m-%d %H',received,'+8 hours'),count(*)
                FROM production_events WHERE received BETWEEN ? AND ? GROUP BY 1""",bounds):
            if key in bins: bins[key]["received"]=count
        recent=db.execute("SELECT received,lot,outcome FROM production_events ORDER BY received DESC LIMIT 4").fetchall()
    today=now.astimezone(BEIJING).date().isoformat()
    results={}
    with readonly(tasks) as db:
        db.execute("BEGIN")
        for key,result,count in db.execute("""SELECT strftime('%Y-%m-%d %H',at,'+8 hours'),result,count(*)
                FROM tasks WHERE at BETWEEN ? AND ? AND result!='cancelled' GROUP BY 1,2""",bounds):
            if key in bins: bins[key]["sent"]+=count
            if key and key.startswith(today): results[result]=results.get(result,0)+count
        publications=db.execute("""SELECT at,screen,result FROM tasks WHERE result!='cancelled'
                                ORDER BY at DESC LIMIT 4""").fetchall()
    return dict(hours=list(bins.values()),results=results,recent=recent,publications=[(at,k.removeprefix("SIM-"),result) for at,k,result in publications])


HERE=Path(__file__).parent


class Application(Strict):
    targets: list[Ref] = Field(min_length=1,max_length=100)
    epoch: str


class DisplayBatch(Application):
    style: FieldStyle
    template_id: int | None = Field(default=None,gt=0)
    source: Ref | None = None
    allow_mismatch: bool=False
    publish: bool=False


class BindingBatch(Application):
    lot: str = Field(max_length=64,pattern=r"^[A-Za-z0-9_-]*$")
    lotVersion: int = Field(ge=0)
    live: bool


def bind_batch(publisher,item):
    lab=publisher.lab
    cat=lab.catalogue
    if publisher.observer or not (cat.path.parent/"enabled").is_file():
        raise HTTPException(403,"请通过主管理入口修改已启用的配置库")
    if len({r.screen for r in item.targets})!=len(item.targets):
        raise HTTPException(422,"设备重复")
    with publisher.gate,lab.lock,closing(sqlite3.connect(cat.path.as_uri()+"?mode=rw",uri=True)) as db,db:
        if publisher.epoch!=item.epoch or publisher.live!=item.live:
            raise HTTPException(409,"总开关状态已改变，请重新确认")
        db.execute("BEGIN IMMEDIATE")
        if item.lot and not db.execute("SELECT 1 FROM lots WHERE id=? AND enabled=1 AND version=?",
                                       (item.lot,item.lotVersion)).fetchone():
            raise HTTPException(409,"停车场已变更或已停用，请重新选择")
        targets=lab.state(history=False)["targets"]
        before=[]
        for r in item.targets:
            t=targets.get(r.screen)
            if not t or t["binding"]!=r.binding or t["profile"]["revision"]!=r.revision or t["occupied"]:
                raise HTTPException(409,r.screen+" 档案或状态变化、测试占用或回执未决，整批未保存")
            if t["lot"]==item.lot:
                raise HTTPException(409,"包含无需变更的设备，请重新选择")
            before.append(lot_registry.screen_state(db,r.screen))
        cat._backup()
        at=lot_registry.stamp()
        version=lot_registry.changed(db,at)
        for old in before:
            k=old["id"]
            db.execute("UPDATE screens SET version=version+1 WHERE id=?",(k,))
            db.execute("DELETE FROM bindings WHERE screen=?",(k,))
            if item.lot:
                db.execute("INSERT INTO bindings VALUES(?,?)",(k,item.lot))
            lot_registry.audit_screen(db,k,old,at,version,"屏幕批量绑定" if item.lot else "屏幕批量解绑")
        db.commit()
        for old in before:
            publisher.tickets.pop(old["id"],None)
        publisher.wake.set()
        return dict(count=len(before),version=version)


class Switch(Strict):
    enabled: bool
    epoch: str


class Confirm(Strict):
    screen: str=Field(pattern=r"^[0-9]{1,20}$")
    ticket: str=Field(min_length=32,max_length=32)


def extend(html):
    html=html.replace('<script src="/receive.js"', '<script src="/dashboard.js" defer></script><script src="/receive.js"')
    html=html.replace("</style>",'</style><link rel="stylesheet" href="/display.css">')
    html=html.replace("<p>发布记录</p>","")
    return html.replace("</html>",'<script src="/field.js" defer></script><script src="/field-nav.js" defer></script></html>')


def mount(app,catalogue,private,path,status,vendor=None,*,owner=None,observer=None):
    catalogue.publish_status=status
    with catalogue.lock:
        if not observer:
            first_install(catalogue)
        lab=install(app,catalogue,private,path,bool(observer))
        publisher=Publisher(lab,vendor,owner=owner,observer=observer)
    audit=lot_registry.audit_screen

    def guard_binding(db,key,old,at,version,action):
        current=lot_registry.screen_state(db,key)
        if old and (current["deleted"] or current["lot"]!=old["lot"]) and lab.busy(key):
            raise HTTPException(409,"该屏由测试占用或存在未决回执，请先核查")
        audit(db,key,old,at,version,action)
        publisher.wake.set()

    lot_registry.audit_screen=screen_registry.audit_screen=guard_binding

    @app.get("/dashboard.js")
    def dashboard_script():
        return FileResponse(HERE/"dashboard.js",media_type="text/javascript")

    @app.get(PREFIX+"/dashboard",dependencies=private)
    def dashboard():
        return dashboard_summary(catalogue.events,lab.path,datetime.now(UTC))

    @app.get("/field-nav.js")
    def script():
        return FileResponse(HERE/"field_nav.js",media_type="text/javascript")

    @app.post(PREFIX+"/bindings",dependencies=private)
    def bindings(item:BindingBatch):
        return bind_batch(publisher,item)

    @app.post(PREFIX+"/display-batch",dependencies=private)
    def display_batch(item:DisplayBatch):
        return publisher.configure(item)

    @app.post(PREFIX+"/apply",dependencies=private)
    def apply_version(item:Application):
        return publisher.apply_version(item.targets,item.epoch)

    @app.post(PREFIX+"/switch",dependencies=private)
    def switch(item:Switch):
        return publisher.switch(item.enabled,item.epoch)

    @app.post(PREFIX+"/prepare",dependencies=private)
    def prepare(item:Setting,request:Request):
        return publisher.prepare(item,request.cookies["parkbeam_local_session"])

    @app.post(PREFIX+"/send",dependencies=private)
    def send(item:Confirm,request:Request):
        return publisher.manual(item.screen,item.ticket,request.cookies["parkbeam_local_session"])

    @app.get(PREFIX+"/health",dependencies=private)
    def health():
        from fastapi.responses import JSONResponse
        return JSONResponse(publisher.health.report(),headers={"Cache-Control":"no-store"})

    def run():
        try:
            publisher.health.pulse()
            publisher.run()
        finally:
            publisher.health.stopped=True
            publisher.health.flush(True)

    publisher.health.flush(True)
    if not observer:
        workers=[threading.Thread(target=publisher.maintain,name="publication-expiry",daemon=True)]
        if vendor:
            publisher.health.runner=threading.Thread(target=run,name="display-publisher",daemon=True)
            workers.append(publisher.health.runner)
        original=app.router.lifespan_context
        @asynccontextmanager
        async def lifecycle(instance):
            async with original(instance) as state:
                for worker in workers:
                    worker.start()
                try:
                    yield state
                finally:
                    publisher.stop.set()
                    publisher.wake.set()
                    for worker in workers:
                        worker.join(timeout=12)
        app.router.lifespan_context=lifecycle
    return lab
