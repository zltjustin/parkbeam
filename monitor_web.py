"""Authenticated, read-only access to the collector's atomic summary."""
import json
from core.example_policy import MONITOR_FRESH
from datetime import datetime, UTC
from pathlib import Path
from fastapi import Request, HTTPException
from fastapi.responses import FileResponse

SUMMARY = Path("/var/lib/parkbeam-monitor/summary.json")


def read_summary():
    try:
        with SUMMARY.open("rb") as src:
            data = json.loads(src.read(262144))
        age = (datetime.now(UTC)-datetime.fromisoformat(data["at"])).total_seconds()
        if data["version"]!=1 or not all(k in data for k in
                ("host","tasks","files","days","counts","backup","issues","enabled","removed","checked")):
            raise ValueError()
        return dict(data, stale=age>MONITOR_FRESH or age< -60 or SUMMARY.with_name("failed").exists())
    except (OSError,ValueError,KeyError,TypeError):
        raise HTTPException(503,"Monitor unavailable") from None


def install(web):
    @web.app.get("/monitor.js")
    def script():
        return FileResponse(web.asset("monitor.js"),media_type="text/javascript")

    @web.app.get("/demo/runtime")
    def runtime(request: Request):
        if not web.active(request):
            raise HTTPException(401)
        return read_summary()
