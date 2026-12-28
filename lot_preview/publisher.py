"""Only the production owner may restore the saved master switch. A single runner owns all writes for this service."""
from contextlib import closing, nullcontext
from concurrent.futures import ThreadPoolExecutor
import json
import math
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from .display import virtual_id
from .field import FieldStyle, DEFAULT, stamp, effective_profile, check
from .publish_vendor import packet, capture_manual_request, SubmissionRejected
from .publish_monitor import Health


from core.example_policy import AUTO_INTERVAL


def reject(reason):
    raise HTTPException(409,reason)


def target_value(t,lots):
    lot=lots.get(t["lot"],{})
    n=lot.get("spaces")
    if not lot.get("enabled"):
        return None
    if lot.get("status")=="CLOSED" and n is None and "spaces" in lot:
        return [t["lot"],t["generation"],"0"]
    if lot.get("status")!="OPEN" or type(n)!=int or not 0<=n<=2147483647:
        return None
    if lot.get("capacity") is not None and n>lot["capacity"]:
        return None
    return [t["lot"],t["generation"],str(n)]


def compatible(k,p,value):
    try:
        packet(k,FieldStyle.model_validate(p["template"] or DEFAULT),value[-1])
        return True
    except ValueError:
        return False


def recovery_reason(t,p,value,epoch):
    # Never replay an ambiguous submission merely because a switch or network changed.
    if not value or not p.get("autoAt"):
        return ""
    failed=value==p.get("failedTarget")
    if failed and p.get("failure") not in ("failed","offline"):
        return ""
    if p.get("refreshReason"):
        return p["refreshReason"]
    if epoch and p.get("autoEpoch")!=epoch:
        return "总开关重新开启"
    if t.get("restoredAt") and t["restoredAt"]>p["autoAt"]:
        return "设备恢复在线"
    if (failed and not p.get("retryUsed") and p.get("failedAt") and
            (t.get("trustedAt") or "")>p["failedAt"]):
        return "设备服务商同步恢复"
    return ""


def master_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sender_setting(
        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
        epoch TEXT NOT NULL, changed TEXT NOT NULL)""")


def save_master(db,enabled,epoch):
    at=stamp()
    changed=db.execute("""INSERT INTO sender_setting VALUES(1,?,?,?)
        ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled,epoch=excluded.epoch,changed=excluded.changed
        WHERE enabled<>excluded.enabled OR (excluded.enabled=1 AND epoch<>excluded.epoch)""",
        (int(enabled),epoch,at)).rowcount
    if changed:
        db.execute("INSERT INTO publication_changes(at) VALUES(?)",(at,))


class Publisher:
    @property
    def live(self):
        if self.observer:
            return self.observer()
        return self._live

    @live.setter
    def live(self,value):
        if not self.owner:
            self._live=value
            return
        with self.switch_lock:
            # Stop dispatch before doing any I/O. Never start before commit.
            if not value:
                self._live=False
                self.owner.set(False)
            with closing(self.lab.connect()) as db,db:
                save_master(db,value,self.epoch)
            if value:
                self.owner.set(True)
                self._live=True

    def __init__(self, lab, vendor=None, *,owner=None,observer=None):
        self.clock=time.time
        self.owner=owner
        self.observer=observer
        self.lab=lab
        self.vendor=vendor
        self.switch_lock=threading.Lock()
        self._live=False
        self.epoch=secrets.token_hex(12)
        self.gate=threading.Lock()
        self.wire=threading.Condition()
        self.active_devices={}
        self.device_epoch={}
        self.query_errors={}
        self.wake=threading.Event()
        self.stop=threading.Event()
        self.fault=""
        self.halted=False
        self.health=Health(self)
        self.next_poll={}
        self.submitting=set()
        self.tickets={}
        with closing(lab.connect()) as db,db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS delivery(task INTEGER PRIMARY KEY,device TEXT,sno TEXT,desired TEXT);
            CREATE TABLE IF NOT EXISTS delivery_log(at TEXT,task INTEGER,action TEXT);
            CREATE INDEX IF NOT EXISTS delivery_by_task ON delivery_log(task);
            CREATE INDEX IF NOT EXISTS pending_age ON tasks(at) WHERE finished IS NULL;
            CREATE INDEX IF NOT EXISTS task_started ON tasks(at);
            CREATE INDEX IF NOT EXISTS task_day ON tasks(finished,result);
            CREATE INDEX IF NOT EXISTS auto_success ON tasks(screen,origin,id) WHERE result='success';
            CREATE INDEX IF NOT EXISTS live_tasks ON tasks(result,id);
            """)
            if not observer:
                # A previous process may have stopped between submit and receipt.
                for row in db.execute("SELECT screen,data FROM profiles").fetchall():
                    p=json.loads(row["data"])
                    if p.get("blocked"):
                        old=db.execute("""SELECT desired FROM delivery WHERE device=?
                            ORDER BY task DESC LIMIT 1""",(row["screen"].removeprefix("SIM-"),)).fetchone()
                        p["failedTarget"]=json.loads(old[0]) if old else None
                        p.pop("blocked")
                        lab.save(db,row["screen"],p)
        if owner and not observer:
            with closing(lab.connect()) as db,db:
                master_schema(db)
                saved=db.execute("SELECT enabled,epoch FROM sender_setting WHERE id=1").fetchone()
            if saved and saved[0]==1 and vendor:
                epoch=saved[1]
                if isinstance(epoch,str) and len(epoch)==24 and all(c in "0123456789abcdef" for c in epoch):
                    # Reuse the delivery epoch so a restart is not a new activation.
                    self.epoch=epoch
                    owner.set(True)
                    self._live=True
        lab.publisher=self
        if not observer:
            self.expire_pending()

    def configure(self,item):
        """One guarded transaction for saved styles and optional normal queue requests."""
        ids=[x.screen for x in item.targets]
        if self.observer or len(ids)!=len(set(ids)) or (item.source and item.template_id):
            reject("请在主管理入口选择唯一来源和不重复的设备")
        with self.gate,self.lab.lock,closing(self.lab.connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            data=self.lab.state(history=False)
            targets=data["targets"]
            if item.publish and (not self.live or not self.vendor or item.epoch!=self.epoch):
                reject("发送状态变化，整批未保存，请刷新核对")
            origin="default"
            style=DEFAULT
            spec=None
            if item.source:
                src=check(item.source,targets,db)
                origin=item.source.screen
                style=src.get("template")
                spec=targets[origin]["spec"]
            elif item.template_id:
                origin="template:"+str(item.template_id)
                row=db.execute("SELECT style FROM display_templates WHERE id=?",(item.template_id,)).fetchone()
                style=json.loads(row[0]) if row else None
            if not style or style!=item.style.model_dump():
                reject("来源已更改或删除，请刷新后重新选择")
            size=f"{item.style.width}×{item.style.height} "
            changed=0
            for ref in item.targets:
                k=ref.screen
                p=check(ref,targets,db)
                t=targets[k]
                if p["hold"] or p["pending"] or t["applying"]:
                    reject(k+" 已占用、等待回执或正在排队，整批未保存")
                if not item.allow_mismatch and (not t["spec"].startswith(size) or
                                                (spec is not None and spec!=t["spec"])):
                    reject(k+" 规格不同或未知，请核对后确认")
                if p.get("template")!=style:
                    p.update(template=style,version=p["version"]+1)
                    self.lab.persist(db,k,p,"copy",origin)
                    changed+=1
                if item.publish:
                    if not t["canPublishStyle"]:
                        reject(k+" 不符合发布条件，整批未保存")
                    self.queue_saved(db,k,p,t,data["lots"])
            db.commit()
            for k in ids:
                self.tickets.pop(k,None)
            if item.publish:
                self.wake.set()
            return dict(count=len(ids),changed=changed,queued=len(ids) if item.publish else 0)

    def queue_saved(self,db,k,p,t,lots):
        value=target_value(t,lots)
        if not value:
            reject(k+" 缺少有效余位")
        try:
            packet(k,FieldStyle.model_validate(p["template"]),value[-1])
        except ValueError:
            reject(k+" 参数无法用于当前余位")
        p["applyRequest"]=dict(epoch=self.epoch,version=p["version"],binding=t["binding"],
                               generation=t["generation"],until=self.clock()+120)
        self.lab.persist(db,k,p,"apply")

    def apply_version(self,refs,epoch):
        """Atomically validate a batch. Only the publisher can perform network I/O."""
        if self.observer:
            reject("请使用主管理入口")
        if not refs or len({r.screen for r in refs})!=len(refs):
            reject("请选择设备，不可重复")
        with self.gate,self.lab.lock,closing(self.lab.connect()) as db,db:
            if (not self.live or not self.vendor or epoch!=self.epoch):
                reject("未接入发送服务、总开关关闭或状态已变化")
            db.execute("BEGIN IMMEDIATE")
            data=self.lab.state(history=False)
            changed=[]
            for ref in refs:
                k=ref.screen
                p=check(ref,data["targets"],db)
                t=data["targets"][k]
                if not t["canApply"]:
                    reject(k+" 不可应用，请检查版本、余位、占用、单屏开关和在线状态")
                self.queue_saved(db,k,p,t,data["lots"])
                changed.append(k)
            db.commit()
            for k in changed:
                self.tickets.pop(k,None)
            self.wake.set()
            return {"count":len(changed)}

    def decorate(self,data):
        data.update(live=self.live,secondary=bool(self.observer),epoch=self.epoch,connected=bool(self.vendor),fault=self.fault+(getattr(self.vendor,"cooldown_hint",lambda:"")() if self.fault else ""))
        for k,t in data["targets"].items():
            p=effective_profile(t,t["profile"])
            t["sendEnabled"]=bool(p.get("sendEnabled"))
            t["cooldown"]=max(0,math.ceil(p.get("nextAuto",0)-self.clock()))
            request=p.get("applyRequest") or {}
            t["applying"]=bool(data["live"] and request.get("epoch")==self.epoch and
                request.get("version")==p["version"] and request.get("binding")==t["binding"] and
                request.get("generation")==t["generation"] and request.get("until",0)>self.clock())
            t["canPublishStyle"]=bool(not self.observer and self.vendor and self.live and
                t["sendEnabled"] and not p["pending"] and not p["hold"] and
                not t["offline"] and not t["applying"] and target_value(t,data["lots"]))
            t["canApply"]=bool(t["canPublishStyle"] and p.get("template"))
            t["due"]=t["cooling"]=False
            value=target_value(t,data["lots"])
            t["recovery"]=recovery_reason(t,p,value,None if self.observer else self.epoch) if data["live"] else ""
            if not t["sendEnabled"]: msg="单屏发送已关"
            elif p["pending"]:
                msg="回执查询异常，按原任务号重查" if p["pending"] in getattr(self,"query_errors",{}) else "等待设备服务商回执"
            elif p["hold"]: msg="测试占用，暂停自动推送"
            elif not t["lot"]: msg="未绑定"
            elif not data["live"]: msg="总开关已关"
            elif t["offline"]: msg="离线或状态过期"
            elif not value: msg="等待有效余位"
            elif not t["applying"] and not t["recovery"] and value==p.get("delivered"): msg="最新余位执行成功"
            elif not t["applying"] and not t["recovery"] and value==p.get("failedTarget"):
                msg="明确失败，等待恢复或余位变化" if p.get("failure") in ("offline","failed") else "结果不明，等待余位变化"
            elif t["cooldown"]:
                t["cooling"]=True
                msg=f"合并变化，约 {t['cooldown']} 秒后推送"
            elif not compatible(k,p,value):
                msg="余位数字或分区不适配，请调整屏幕参数"
                t["blockedStyle"]=True
            else:
                t["due"]=True
                msg=(t["recovery"]+"，" if t["recovery"] else "")+"等待推送最新余位"
            t.pop("trustedAt",None)
            t.pop("restoredAt",None)
            t["link"]=msg
        data["ready"]=bool(not self.observer and self.vendor and data["targets"])
        return data

    def drain_wire(self,keys=None):
        # Caller holds only gate. Completion may take the catalogue lock.
        with self.wire:
            self.wire.wait_for(lambda: not self.active_devices if keys is None
                               else self.active_devices.keys().isdisjoint(keys))

    def switch(self,on,epoch):
        if self.observer:
            reject("请在 HTTPS 管理入口操作模拟发布总开关")
        if not on:
            self.live=False
        with self.gate:
            if on and (not self.vendor or epoch!=self.epoch or not self.lab.state(history=False)["ready"] or self.live):
                reject("发送服务未连接、无可用设备或开关状态已变化")
            if on:
                try:
                    self.vendor.login()
                except Exception:
                    self.fault=getattr(self.vendor,"login_error","") or "设备服务商登录失败，总开关保持关闭"
                    self.halted=True
                    self.health.flush(True)
                    reject(self.fault+getattr(self.vendor,"cooldown_hint",lambda:"")())
            if not on:
                self.live=False
                self.drain_wire()
            self.epoch=secrets.token_hex(12)
            self.tickets.clear()
            with closing(self.lab.connect()) as db,db:
                db.execute("INSERT INTO delivery_log VALUES(?,NULL,?)",(stamp(),"sandbox:on" if on else "sandbox:off"))
            if on:
                self.fault=""
                self.halted=False
            self.live=on
            self.health.flush(True)
            self.wake.set()
            return {"live":on}

    def verify(self,k,data,item=None):
        t=data["targets"].get(k)
        if self.observer or not self.vendor or not self.live or not t:
            reject("总开关关闭、发送服务不可用或设备不存在")
        p=t["profile"]
        if not t["sendEnabled"]:
            reject("单屏发送已关闭")
        if t["offline"] or p["pending"]:
            reject("设备离线、状态过期或上次任务尚未核清")
        if item:
            if not p["hold"] or p["revision"]!=item.revision or t["binding"]!=item.binding:
                reject("请先申请测试占用并刷新参数")
            style,digits,desired=item.style,item.digits,None
        else:
            desired=target_value(t,data["lots"])
            if not t["due"]:
                return None
            style,digits=FieldStyle.model_validate(p["template"] or DEFAULT),desired[-1]
        try:
            body=packet(k,style,digits)
        except ValueError:
            reject("数字或分区不适合当前参数，示例 A刷新需开启补位")
        return t,p,desired,style,digits,body

    def prepare(self,item,session):
        with self.lab.lock:
            t,*_=self.verify(item.screen,self.lab.state(),item)
            token=secrets.token_urlsafe(24)
            self.tickets[item.screen]=(token,session,time.monotonic()+60,item,self.epoch)
            return dict(ticket=token,label=t["label"],site=t["site"])

    def manual(self,k,token,session):
        with self.lab.lock:
            auth=self.tickets.get(k)
            if not auth or auth[:2]!=(token,session) or auth[2]<time.monotonic():
                reject("确认已失效，请重新核对")
            del self.tickets[k]
        return self.send(k,auth[4],auth[3])

    def send(self,k,epoch,item=None):
        with self.gate:
            if self.observer or not self.live or self.epoch!=epoch:
                reject("开关状态已变化")
            try:
                self.vendor.login()
            except Exception:
                self.live=False
                self.epoch=secrets.token_hex(12)
                self.fault=(getattr(self.vendor,"login_error","") or "设备服务商认证不可用")+"，已停发"
                self.halted=True
                self.health.flush(True)
                reject(self.fault)
            with self.lab.lock,closing(self.lab.connect()) as db,db:
                if not self.live or epoch!=self.epoch:
                    reject("开关状态已变化")
                current=self.lab.state(k,history=False)
                checked=self.verify(k,current,item)
                if not checked:
                    return
                t,p,desired,style,digits,body=checked
                key=virtual_id(k)
                applying=bool(not item and t["applying"])
                source={} if item else current["lots"].get(t["lot"],{})
                config=dict(style=style.model_dump(),title="现场测试" if item else "参数应用" if applying else "停车场余位",
                            life=t["life"],binding=t["binding"],apply=applying,
                            received=source.get("received"),snapshot=source.get("snapshot"))
                config["protocol"]="local-render"
                if not item:
                    reason=t["recovery"] if not applying else ""
                    config["recovery"]=reason
                    p.update(autoAt=stamp(),autoEpoch=epoch,retryUsed=reason=="设备服务商同步恢复")
                    p.pop("refreshReason",None)
                p.pop("applyRequest",None)
                task=self.lab.add(db,key,t,p,"test" if item else "auto",digits,config,"unknown")
                db.execute("INSERT INTO delivery VALUES(?,?,NULL,?)",(task,k,json.dumps(desired)))
                if not item:
                    p["nextAuto"]=self.clock()+AUTO_INTERVAL
                self.lab.save(db,key,p)
            self.submitting.add(task)
            generation=self.device_epoch.get(k,0)
        try:
            return self._submit(task,k,desired,body,epoch,generation)
        finally:
            self.submitting.discard(task)

    def _submit(self,task,k,desired,body,epoch,generation):
        with self.gate:
            if (not self.live or self.stop.is_set() or self.epoch!=epoch or
                    self.device_epoch.get(k,0)!=generation):
                self.finish(task,k,json.dumps(desired),"cancelled")
                return dict(task=task,result="cancelled")
            with self.wire:
                self.active_devices[k]=task
        try:
            return self._transmit(task,k,desired,body)
        finally:
            self.end_wire(k,task)

    def end_wire(self,k,task):
        with self.wire:
            if self.active_devices.get(k)==task:
                del self.active_devices[k]
            self.wire.notify_all()

    def _transmit(self,task,k,desired,body):
        # The durable unknown state above prevents resubmission after a crash.
        failure="unknown"
        with (capture_manual_request() if desired is None else nullcontext(None)) as captured:
            try:
                sno=self.vendor.submit(*body)
            except SubmissionRejected:
                failure="failed"
                sno=None
            except Exception:
                sno=None
        trace=captured.pop("trace",None) if captured else None
        if captured or trace or sno:
            with closing(self.lab.connect()) as db,db:
                if trace:
                    db.execute("UPDATE tasks SET config=json_set(config,'$.response',json(?)) WHERE id=? AND origin='test'",
                               (json.dumps(trace),task))
                if captured:
                    db.execute("""UPDATE tasks SET config=json_set(config,'$.request',json(?))
                                  WHERE id=? AND origin='test'""",(json.dumps(captured,ensure_ascii=False),task))
                if sno:
                    db.execute("UPDATE delivery SET sno=? WHERE task=?",(sno,task))
                    db.execute("UPDATE tasks SET result='waiting' WHERE id=?",(task,))
        if not sno:
            self.finish(task,k,json.dumps(desired),failure)
            return dict(task=task,result=failure)
        self.wake.set()
        return dict(task=task,result="waiting",sno=sno)

    def finish(self,task,k,desired,result,trace=None):
        with self.lab.lock,closing(self.lab.connect()) as db,db:
            key=virtual_id(k)
            p=json.loads(db.execute("SELECT data FROM profiles WHERE screen=?",(key,)).fetchone()[0])
            if p["pending"]!=task:
                self.next_poll.pop(task,None)
                return
            done=result!="waiting"
            if trace:
                db.execute("""UPDATE tasks SET config=json_set(config,'$.receipt',json(?),
                    '$.queries',coalesce(json_extract(config,'$.queries'),0)+1) WHERE id=? AND origin='test'""",
                    (json.dumps(trace),task))
            if done:
                self.next_poll.pop(task,None)
                self.query_errors.pop(task,None)
                target=json.loads(desired)
                p.update(pending=0,delivered=target if result=="success" else None)
                if result=="cancelled":
                    p["refreshReason"]="开关变化取消提交"
                elif target is not None:
                    p.update(failedTarget=None if result=="success" else target,
                             failedAt=None if result=="success" else stamp(),
                             failure=None if result=="success" else result)
                self.lab.save(db,key,p)
            if not done:
                last=db.execute("SELECT action FROM delivery_log WHERE task=? ORDER BY rowid DESC LIMIT 1",(task,)).fetchone()
                if last and last[0]=="waiting":
                    return
            db.execute("UPDATE tasks SET result=?,finished=? WHERE id=?",(result,stamp() if done else None,task))
            db.execute("INSERT INTO delivery_log VALUES(?,?,?)",(stamp(),task,result))

    def expire_pending(self):
        """Local settlement only. Never submit or query a vendor during recovery."""
        if self.observer:
            return
        cutoff=(datetime.now(UTC)-timedelta(minutes=10)).isoformat(timespec="microseconds")
        with closing(self.lab.connect()) as db:
            rows=db.execute("""SELECT task,device,desired,sno,result FROM tasks JOIN delivery ON id=task
                WHERE finished IS NULL AND at<=?""",(cutoff,)).fetchall()
        for task,k,desired,sno,result in rows:
            if task in self.submitting:
                continue
            # finish checks the screen's exact pending id under the registry lock.
            self.finish(task,k,desired,"timeout" if sno and result=="waiting" else "unknown")

    def maintain(self):
        while not self.stop.is_set():
            previous=self.health.expiry_failed
            try:
                self.expire_pending()
                self.health.expiry_failed=False
            except Exception:
                self.health.expiry_failed=True
            if previous!=self.health.expiry_failed:
                self.health.flush(True)
            self.stop.wait(5)

    def poll(self):
        if self.observer:
            return
        with closing(self.lab.connect()) as db:
            rows=db.execute("""SELECT id,at,device,sno,desired,origin FROM tasks JOIN delivery ON task=id
                  WHERE result='waiting' AND finished IS NULL AND sno IS NOT NULL""").fetchall()
        def process(row):
            task,at,k,sno,desired,origin=row
            trace=None
            age=(datetime.now(UTC)-datetime.fromisoformat(at)).total_seconds()
            if age<600 and self.next_poll.get(task,0)>time.monotonic():
                return
            if age>=600:
                result="timeout"
            elif not self.vendor or not self._query_allowed(k,task):
                return
            else:
                with (capture_manual_request() if origin=="test" else nullcontext(None)) as captured:
                    try:
                        result=self.vendor.query(k,sno)
                    except Exception:
                        # Query only: retain the original sno, never resubmit the command.
                        result="retry"
                    if result in ("retry","invalid"):
                        self.query_errors[task]=self.query_errors.get(task,0)+1
                        result="waiting"
                    else:
                        self.query_errors.pop(task,None)
                    trace=captured.get("trace") if captured else None
                self.health.query=stamp()
                self.next_poll[task]=time.monotonic()+min(60,5*2**min(4,self.query_errors.get(task,0)))
            self.finish(task,k,desired,result,trace)
            self.health.pulse()
        self.parallel(process,rows)
        for task in set(self.query_errors).difference(r[0] for r in rows):
            self.query_errors.pop(task,None)
        self.health.poll=stamp()

    @staticmethod
    def parallel(fn,items):
        if len(items)<2:
            for item in items:
                fn(item)
            return
        with ThreadPoolExecutor(max_workers=4,thread_name_prefix="screen") as workers:
            for _ in workers.map(fn,items):
                pass

    def _query_allowed(self,k,task):
        with self.lab.lock:
            t=self.lab.state(k,history=False)["targets"].get(k)
            return bool(t and t["profile"]["pending"]==task)

    def cycle(self):
        try:
            self.poll()
            self.health.poll_failed=bool(self.query_errors)
        except Exception:
            self.health.poll_failed=True
            raise
        if not self.live:
            return
        epoch=self.epoch
        data=self.lab.state(history=False)
        self.health.scan=stamp()
        def dispatch(k):
            if not self.live or self.stop.is_set():
                return
            try:
                self.send(k,epoch)
            except HTTPException as exc:
                self.fault=k+" "+str(exc.detail)
            self.health.pulse()
        self.parallel(dispatch,[k for k,t in data["targets"].items() if t["due"]])

    def run(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                self.cycle()
            except Exception:
                self.live=False
                self.epoch=secrets.token_hex(12)
                self.fault="发布数据或服务异常，已停发，请核查"
                self.halted=True
            self.health.pulse()
            self.wake.wait(1)
