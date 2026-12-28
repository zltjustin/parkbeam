import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

BJ = timezone(timedelta(hours=8))
app = FastAPI(openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1","localhost"])



DB = None
registry = None
ERROR_DB = Path("/var/lib/parkbeam-errors/recent.sqlite")
LOTS = {}
production = False
salt = secrets.token_bytes(16)
digest = None
local_identity = None
session = None
expires = 0
attempts = []


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method == "POST" and request.headers.get("x-demo-ui") != "1":
        return Response(status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'; object-src 'none'")
    return response


@app.get("/")
def index():
    return FileResponse(asset("receive.html"))


def asset(name):
    root = Path(__file__).parent
    return (root/"admin_ui" if production else root)/name


@app.get("/receive.js")
def script():
    return FileResponse(asset("receive.js"),media_type="text/javascript")


def active(request):
    return bool(session and time.monotonic()<expires and request.cookies.get("parkbeam_local_session")==session)


@app.get("/demo/state")
def state(request: Request):
    return dict(production=production,setup=not production and digest is None, signed=active(request))


@app.post("/demo/login")
async def login(request: Request, response: Response):
    global digest, session, expires, local_identity
    try:
        data = await request.json()
        user, password = data["user"], data["password"]
    except (ValueError, TypeError, KeyError):
        raise HTTPException(400) from None
    now = time.monotonic()
    attempts[:] = [t for t in attempts if now-t<60]
    if len(attempts)>=6:
        raise HTTPException(429)
    attempts.append(now)
    if not isinstance(user,str) or not 1<=len(user.strip())<=48 or not isinstance(password,str) or not 12<=len(password)<=128:
        raise HTTPException(401)
    value = hashlib.pbkdf2_hmac("sha256",password.encode(),salt,600000)
    if not production and digest is None and data.get("setup") is True:
        local_identity = user
        digest = value
    if user != local_identity or not digest or not secrets.compare_digest(value,digest):
        raise HTTPException(401)
    attempts.clear()
    session = secrets.token_urlsafe(32)
    expires = now+3600
    response.set_cookie("parkbeam_local_session",session,max_age=3600,httponly=True,samesite="strict")
    return {"ok":True}


@app.post("/demo/logout")
async def logout(request: Request, response: Response):
    global session
    if active(request):
        session = None
    response.delete_cookie("parkbeam_local_session")
    return {"ok":True}


def boundary(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo or dt.year<2:
        raise ValueError
    return dt.replace(tzinfo=BJ).astimezone(UTC).isoformat()


def query(db, now, lot, result, start, end, page, archive=False, details=True):
    db.row_factory = sqlite3.Row
    db.execute("BEGIN")
    midnight = now.astimezone(BJ).replace(hour=0,minute=0,second=0,microsecond=0)
    v2=db.execute("PRAGMA user_version").fetchone()[0]==2
    current={}
    window={}
    if v2:
        summary=db.execute("SELECT today,stale FROM daily WHERE day=?",(midnight.date().isoformat(),)).fetchone()
        summary=dict(summary) if summary else dict(today=0,stale=0)
        meta=dict(db.execute("SELECT * FROM metadata"))
        last=meta["last"] or None
        for r in db.execute("SELECT * FROM current_values"):
            item=dict(r)
            item.pop("prior_time")
            if item["previous"]:
                item["previous"]=json.loads(item["previous"])
            current[r["lot"]]=item
        window=dict(earliest=db.execute("SELECT min(received) FROM events").fetchone()[0],
                    truncated=meta.get("truncated")=="1",limited=meta.get("limited")=="1")
    else:
        summary = db.execute("""SELECT count(*) today,count(*) filter(where outcome='STALE') stale
            FROM production_events WHERE received>=? AND received<?""",
            (midnight.astimezone(UTC).isoformat(),(midnight+timedelta(days=1)).astimezone(UTC).isoformat())).fetchone()
        last = db.execute("SELECT max(received) FROM production_events").fetchone()[0]
        for row in db.execute("""SELECT e.* FROM latest l CROSS JOIN production_events e
                WHERE l.id=e.id AND l.lot=e.lot AND e.outcome='ACCEPTED'"""):
            previous = db.execute("""SELECT body FROM production_events WHERE lot=? AND outcome='ACCEPTED'
                AND observed<? ORDER BY observed DESC LIMIT 1""",(row["lot"],row["observed"])).fetchone()
            current[row["lot"]] = dict(row,previous=json.loads(previous[0]) if previous else None)
    payload=dict(now=now.isoformat(),lots=LOTS,current=current,last=last,**dict(summary),**window)
    if not details:
        return dict(payload,total=int(meta["retained"]) if v2 else db.execute("SELECT count(*) FROM production_events").fetchone()[0],rows=[])
    conditions, args = ["1"], []
    for condition,value in [("lot=?",lot),("outcome=?",result),("received>=?",start),("received<?",end)]:
        if value:
            conditions.append(condition)
            args.append(value)
    source = (" FROM archived_tests WHERE " if archive else " FROM production_events WHERE ")+" AND ".join(conditions)
    total = int(meta["retained"]) if v2 and not args and not archive else db.execute("SELECT count(*)"+source,args).fetchone()[0]
    rows = db.execute("SELECT *"+source+" ORDER BY received DESC,id DESC LIMIT 10 OFFSET ?",
                      [*args,(page-1)*10])
    return dict(payload,
                total=total,rows=[dict(r) for r in rows])


@app.get("/demo/errors")
def errors(request: Request, lot:str="", code:str="", start:str="", end:str="",
           page:int=Query(1,ge=1,le=10)):
    if not active(request):
        raise HTTPException(401)
    if not production:
        return dict(rows=[],total=0,retained=0,preview=True,now=datetime.now(UTC).isoformat())
    try:
        a,b = start and boundary(start),end and boundary(end)
        if a and b and a>=b:
            raise ValueError
    except (ValueError,OverflowError):
        raise HTTPException(400) from None
    try:
        with closing(sqlite3.connect(ERROR_DB.as_uri()+"?mode=ro",uri=True,timeout=.3)) as db:
            db.row_factory = sqlite3.Row
            recent = db.execute("SELECT * FROM errors ORDER BY seq DESC LIMIT 100").fetchall()
        matches = [dict(r) for r in recent if (not lot or r["lot"]==lot)
                   and (not code or r["code"]==code) and (not a or r["received"]>=a)
                   and (not b or r["received"]<b)]
        return dict(rows=matches[(page-1)*10:page*10],total=len(matches),
                    retained=len(recent),now=datetime.now(UTC).isoformat())
    except sqlite3.Error:
        raise HTTPException(503) from None


def split_history(db):
    if db.execute("PRAGMA user_version").fetchone()[0]==2:
        return
    # Only the two explicitly documented batches. No change to source or snapshot.
    predicate = "id GLOB 'example_round_a_*' OR id GLOB 'example_round_b_*'"
    db.execute("CREATE TEMP VIEW archived_tests AS SELECT * FROM main.production_events WHERE "+predicate)
    db.execute("CREATE TEMP VIEW production_events AS SELECT * FROM main.production_events WHERE NOT ("+predicate+")")


@app.get("/demo/data")
def data(request: Request,lot:str="",result:Literal["","ACCEPTED","STALE"]="",
         start:str="",end:str="",page:int=Query(1,ge=1,le=10000000),archive:bool=False,details:bool=True):
    if not active(request):
        raise HTTPException(401)
    try:
        a,b = start and boundary(start),end and boundary(end)
        if a and b and a>=b:
            raise ValueError
    except (ValueError,OverflowError):
        raise HTTPException(400) from None
    try:
        with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True,timeout=.3)) as db:
            if production:
                split_history(db)
            payload = query(db,datetime.now(UTC),lot,result,a,b,page,archive and production,details)
            if production:
                lots,_,removed = registry.read()
                payload["registry"] = lots
                payload["lots"] = {r["id"]:r["name"] for r in lots}
                payload["removed"] = {k:v+"（已删除）" for k,v in removed.items()}
                payload["current"] = {k:v for k,v in payload["current"].items() if k in payload["lots"]}
                payload["archive"] = archive
                meta = dict(db.execute("SELECT name,value FROM metadata"))
                payload["snapshot"] = meta["snapshot"]
                payload["service"] = meta["service"]
            return payload
    except (sqlite3.Error, KeyError):
        raise HTTPException(503) from None


