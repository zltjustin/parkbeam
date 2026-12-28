"""Observe finished V1 replies without changing ingress or replaying requests."""
import hmac
import json
import logging
import os
import queue
import re
import threading
import time
from contextlib import closing
from datetime import UTC, datetime

import ingress
from error_store import ROOT, append, open_store

pending = queue.Queue(maxsize=256)
logger = logging.getLogger("uvicorn.error")
last_warning = -100.0
reasons = {
    "UNAUTHORIZED":"身份认证失败", "LOT_DENIED":"停车场编号未授权",
    "INVALID_SPACES":"余位与运营状态不匹配", "INVALID_TIME":"采集时间格式错误或晚于接收时间",
    "EVENT_ID_CONFLICT":"事件编号对应不同内容", "TIME_CONFLICT":"同场采集时间冲突",
    "NOT_READY":"接收配置不可用", "STORE_UNAVAILABLE":"接收库不可用",
    "INVALID_BODY":"请求体格式错误", "OTHER":"其他接收错误"
}
fields = {"siteRef":"停车场编号","sampleRef":"事件编号","freeCount":"余位",
          "status":"运营状态","sampleTime":"采集时间"}


def warning():
    global last_warning
    now = time.monotonic()
    if now-last_warning>=60:
        logger.warning("Error audit unavailable or incomplete")
        last_warning = now


def writer():
    while True:
        try:
            with closing(open_store(ROOT)) as db:
                while True:
                    record = pending.get()
                    try:
                        if record is None:
                            return
                        append(db,record)
                    finally:
                        pending.task_done()
        except Exception:
            warning()
            time.sleep(2)


def describe(raw, authenticated, status, code):
    if code not in reasons:
        code = "OTHER"
    result = dict(received=datetime.now(UTC).isoformat(),lot="",status=status,code=code,
                  reason=reasons[code],body={})
    if not authenticated or status==401 or not raw or len(raw)>4096:
        return result
    try:
        obj = json.loads(raw)
    except (ValueError,RecursionError,UnicodeError):
        return result
    if not isinstance(obj,dict):
        return result
    if code=="INVALID_BODY":
        try:
            ingress.Event.model_validate(obj)
        except ingress.RequestValidationError:
            pass
        except ValueError as exc:
            labels = []
            for err in exc.errors(include_input=False,include_context=False,include_url=False)[:6]:
                name = fields.get(err["loc"][0] if err["loc"] else None)
                kind = err["type"]
                label = {"missing":"缺失","greater_than_equal":"不能为负数",
                         "less_than_equal":"超出范围","int_type":"须为整数"}.get(kind,"格式错误")
                labels.append(name+label if name else "存在额外字段")
            result["reason"] = "、".join(dict.fromkeys(labels)) or reasons[code]
    token = os.environ.get("PARKBEAM_DEMO_TOKEN","")
    safe = result["body"]
    for key in fields:
        if key not in obj:
            continue
        v = obj[key]
        if token and token in str(v):
            safe[key] = "已隐藏"
        elif key=="freeCount" and (v is None or type(v) is int and abs(v)<10**12):
            safe[key] = v
        elif key=="status" and v in ("OPEN","CLOSED","UNKNOWN"):
            safe[key] = v
        elif isinstance(v,str) and (
            key in ("siteRef","sampleRef") and re.fullmatch(r"[A-Za-z0-9_-]{1,64}",v)
            or key=="sampleTime" and re.fullmatch(r"[0-9TZ+:.\-]{1,40}",v)):
            safe[key] = v
        else:
            safe[key] = "格式异常，已隐藏"
    result["lot"] = safe.get("siteRef","")
    return result


async def app(scope, receive, send):
    if scope["type"]=="lifespan":
        worker = threading.Thread(target=writer,daemon=True)
        try:
            worker.start()
        except RuntimeError:
            warning()
        try:
            return await ingress.app(scope,receive,send)
        finally:
            if worker.is_alive():
                try:
                    pending.put_nowait(None)
                except queue.Full:
                    warning()
                worker.join(timeout=1)
    if (scope["type"]!="http" or scope["path"]!=ingress.PATH or scope["method"]!="POST"
            or (scope.get("client") or ("",))[0] in ("127.0.0.1","::1")):
        return await ingress.app(scope,receive,send)
    raw = bytearray()
    status = 0

    async def capture():
        message = await receive()
        if len(raw)<=4096:
            raw.extend(message.get("body",b"")[:4097-len(raw)])
        return message

    async def observe(message):
        nonlocal status
        if message["type"]=="http.response.start":
            status = message["status"]
        if message["type"]=="http.response.body" and status>=400:
            try:
                token = os.environ.get("PARKBEAM_DEMO_TOKEN","").encode()
                key = next((v for k,v in scope["headers"] if k==b"x-demo-access"),b"")
                authenticated = bool(token) and hmac.compare_digest(token,key)
                body = message.get("body",b"")
                code = json.loads(body).get("code") if body.startswith(b"{") else "OTHER"
                pending.put_nowait(describe(raw,authenticated,status,code))
            except Exception:
                warning()
        await send(message)

    await ingress.app(scope,capture,observe)
