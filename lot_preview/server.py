"""Standalone localhost demo. Run from project root with python -m lot_preview.server."""
import sys
import sqlite3
import time
from contextlib import closing
from datetime import datetime, UTC
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI, Request, Response, HTTPException, Depends, Query
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

import receive_web as web
from .registry import Catalogue, Lot, Sample, Removal

HERE = Path(__file__).parent
temp = TemporaryDirectory(prefix="parkbeam-lot-demo-")
catalogue = Catalogue(Path(temp.name))
app = FastAPI(openapi_url=None)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost"])
app.middleware("http")(web.protect)
DISPLAY_INSTANCE = __name__=="__main__" and "--display" in sys.argv
COOKIE = "display_preview_v1" if DISPLAY_INSTANCE else "local_screen_preview_v3"


def signed(request: Request):
    return bool(web.session and time.monotonic()<web.expires and
                request.cookies.get(COOKIE)==web.session)


def require(request: Request):
    if not signed(request):
        raise HTTPException(401)


private = [Depends(require)]


@app.get("/")
def home():
    html=(HERE/"index.html").read_text(encoding="utf8")
    html=html.replace("</style>",'</style><link rel="stylesheet" href="/display.css">')
    html=html.replace("</html>",'<script src="/display.js" defer></script></html>')
    if DISPLAY_INSTANCE:
        html=html.replace("勿填敏感信息。","虚拟屏草稿、模板和记录保存在本机。勿填敏感信息。")
    return HTMLResponse(html)


@app.get("/receive.js")
def script():
    return FileResponse(HERE/"preview.js",media_type="text/javascript")


@app.get("/lots.js")
def lots_js():
    return FileResponse(HERE/"lots.js",media_type="text/javascript")


@app.get("/demo/state")
def state(request: Request):
    return dict(production=False,setup=web.digest is None,signed=signed(request))


@app.post("/demo/login")
async def login(request: Request,response: Response):
    await web.login(request,Response())
    response.set_cookie(COOKIE,web.session,max_age=3600,httponly=True,samesite="strict")
    return {"ok":True}


@app.post("/demo/logout")
async def logout(request: Request,response: Response):
    if signed(request):
        web.session = None
    response.delete_cookie(COOKIE)
    return {"ok":True}


def bounds(start,end):
    try:
        a,b = start and web.boundary(start),end and web.boundary(end)
        if a and b and a>=b:
            raise ValueError
        return a,b
    except (ValueError,OverflowError):
        raise HTTPException(400) from None


@app.get("/demo/data",dependencies=private)
def data(lot:str="",result:str="",start:str="",end:str="",page:int=Query(1,ge=1,le=100000)):
    a,b = bounds(start,end)
    return catalogue.overview(lot,result,a,b,page)


@app.get("/demo/errors",dependencies=private)
def errors(lot:str="",code:str="",start:str="",end:str="",page:int=Query(1,ge=1,le=10)):
    a,b = bounds(start,end)
    with closing(sqlite3.connect(catalogue.events)) as db:
        db.row_factory = sqlite3.Row
        recent = db.execute("SELECT * FROM errors ORDER BY seq DESC LIMIT 100").fetchall()
    rows = [dict(r) for r in recent if (not lot or lot==r["lot"]) and (not code or code==r["code"])
            and (not a or a<=r["received"]) and (not b or r["received"]<b)]
    return dict(now=datetime.now(UTC).isoformat(),retained=len(recent),total=len(rows),
                rows=rows[(page-1)*10:page*10])


@app.get("/demo/lots",dependencies=private)
def listing():
    return catalogue.overview(management=True)


@app.post("/demo/lots",dependencies=private)
def create(item:Lot):
    if item.version:
        raise HTTPException(400,"新增记录版本错误")
    return commit(item)


@app.post("/demo/lots/{key}",dependencies=private)
def edit(key:str,item:Lot):
    if not item.version or key!=item.id:
        raise HTTPException(400,"创建后不可变更编号")
    return commit(item)


@app.post("/demo/lots/{key}/delete",dependencies=private)
def remove(key:str,item:Removal):
    if key!=item.id:
        raise HTTPException(400,"确认编号不一致")
    return commit(item)


def commit(item):
    try:
        return catalogue.save(item)
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from None
    except (OSError,sqlite3.Error):
        raise HTTPException(503,"备份或配置写入失败，请检查后重试") from None


@app.post("/demo/simulate",dependencies=private)
def simulate(item:Sample):
    with catalogue.lock:
        status,code = catalogue.simulate(item)
        if status==200 and catalogue is lab.catalogue:
            lab.changed(item.id)
    return JSONResponse({"code":code},status_code=status)


from .screens import install
install(app, catalogue, private)
from .outages import install_history

from .display import install as install_display
lab = install_display(app, catalogue, private,
    (HERE if DISPLAY_INSTANCE else Path(temp.name))/"virtual_display.sqlite")


install_history(app, catalogue, private, lab.reconnected)


@app.middleware("http")
async def local_origin(request: Request, call_next):
    if request.method=="POST" and request.url.path.startswith("/demo/panels/"):
        if request.headers.get("origin",str(request.base_url).rstrip("/"))!=str(request.base_url).rstrip("/"):
            return Response(status_code=403)
        length=request.headers.get("content-length","")
        if not length.isdigit() or len(length)>5 or int(length)>8192:
            return Response(status_code=413)
    return await call_next(request)


if __name__=="__main__":
    import uvicorn
    uvicorn.run(app,host="127.0.0.1",port=28089 if DISPLAY_INSTANCE else 28088,access_log=False,proxy_headers=False)

