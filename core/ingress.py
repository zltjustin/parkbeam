"""Standalone change-event inbox. Never opens the simulation database."""
import hmac
import os
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
PATH = "/demo/events"

if os.getenv("PARKBEAM_DEMO_LOT_DB"):
    from lot_access import access
    access.get(os.environ["PARKBEAM_DEMO_LOT_DB"])


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sampleRef: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    siteRef: str = Field(min_length=1, max_length=64)
    freeCount: int | None = Field(ge=0, le=2147483647)
    status: Literal["OPEN", "CLOSED", "UNKNOWN"]
    sampleTime: str


def reply(status, code, event=None, **extra):
    return JSONResponse(dict(success=status == 200, code=code, sampleRef=event, **extra),
                        status_code=status)


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return reply(422, "INVALID_BODY")


def save(db, event, observed):
    db.execute("PRAGMA synchronous=FULL")
    db.execute("BEGIN IMMEDIATE")
    db.execute("""CREATE TABLE IF NOT EXISTS inbox(
        id TEXT PRIMARY KEY, lot TEXT, observed TEXT, body TEXT,
        received TEXT, outcome TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS latest(
        lot TEXT PRIMARY KEY, observed TEXT, id TEXT)""")
    key = event.sampleRef
    body = event.model_dump_json()
    prior = db.execute("SELECT body,received,outcome FROM inbox WHERE id=?", (key,)).fetchone()
    if prior:
        if prior[0] != body:
            return reply(409, "EVENT_ID_CONFLICT", key)
        return reply(200, "OK", key, arrivalTime=prior[1], result=prior[2], duplicate=True)
    lot = event.siteRef
    last = db.execute("SELECT observed FROM latest WHERE lot=?", (lot,)).fetchone()
    if last and observed == last[0]:
        return reply(409, "TIME_CONFLICT", key)
    received = datetime.now(UTC).isoformat()
    outcome = "STALE" if last and observed < last[0] else "ACCEPTED"
    db.execute("INSERT INTO inbox VALUES(?,?,?,?,?,?)", (key, lot, observed, body, received, outcome))
    if outcome == "ACCEPTED":
        db.execute("INSERT OR REPLACE INTO latest VALUES(?,?,?)", (lot, observed, key))
    db.commit()
    return reply(200, "OK", key, arrivalTime=received, result=outcome, duplicate=False)


@app.post(PATH)
def receive(event: Event, api_key: str = Header(default="", alias="X-Demo-Access"),
            authorization: str = Header(default="")):
    mode = os.getenv("PARKBEAM_DEMO_AUTH", "api_key")
    token = os.getenv("PARKBEAM_DEMO_TOKEN", "")
    registry = os.getenv("PARKBEAM_DEMO_LOT_DB")
    if registry:
        from lot_access import access
        allowed = access.get(registry)
    else:
        allowed = (set(os.getenv("PARKBEAM_DEMO_LOTS", "").split(",")) - {""}) or None
    path = os.getenv("PARKBEAM_DEMO_DB")
    key = event.sampleRef
    if not token or allowed is None or not path or Path(path).name == "mock.sqlite":
        return reply(503, "NOT_READY", key)
    if mode not in ("api_key", "bearer"):
        return reply(503, "NOT_READY", key)
    supplied, expected = (api_key, token) if mode == "api_key" else (authorization, "Bearer " + token)
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        return reply(401, "UNAUTHORIZED", key)
    if event.siteRef not in allowed:
        return reply(403, "LOT_DENIED", key)
    if (event.status == "OPEN") != (event.freeCount is not None):
        return reply(422, "INVALID_SPACES", key)
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", event.sampleTime):
            raise ValueError
        dt = datetime.fromisoformat(event.sampleTime).astimezone(UTC)
        if dt > datetime.now(UTC):
            raise ValueError
    except (ValueError, OverflowError):
        return reply(422, "INVALID_TIME", key)
    try:
        with closing(sqlite3.connect(path, timeout=2)) as db:
            return save(db, event, dt.isoformat(timespec="microseconds"))
    except sqlite3.Error:
        return reply(503, "STORE_UNAVAILABLE", key)
