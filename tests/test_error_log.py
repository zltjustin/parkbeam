import json
import os
import queue
import secrets
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx
import audit_entry as audit
import ingress
import receive_web as web
from error_store import open_store, append


class AuditTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.token = secrets.token_hex(16)
        self.enterContext(patch.dict(os.environ, PARKBEAM_DEMO_TOKEN=self.token, PARKBEAM_DEMO_AUTH="api_key",
            PARKBEAM_DEMO_LOTS="A01",PARKBEAM_DEMO_DB=str(self.root/"isolated.sqlite")))
        self.q = queue.Queue(20)
        self.enterContext(patch.object(audit,"pending",self.q))
        self.c = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=audit.app,client=("client.invalid",1)),
            base_url="http://mock.invalid",headers={"X-Demo-Access":self.token},trust_env=False))
        self.event = dict(sampleRef="a",siteRef="A01",freeCount=8,status="OPEN",
                          sampleTime="2026-01-01T00:00:00Z")

    async def test_replies_and_redaction(self):
        for change in ({},{},{"sampleRef":"b","sampleTime":"2025-01-01T00:00:00Z"}):
            r=await self.c.post(ingress.PATH,json=self.event|change)
            self.assertEqual(r.status_code,200)
        self.assertTrue(self.q.empty())
        for change,code in [
            ({"freeCount":9},"EVENT_ID_CONFLICT"),
            ({"sampleRef":"z"},"TIME_CONFLICT"),
            ({"siteRef":"A02"},"LOT_DENIED"),
            ({"sampleTime":"bad"},"INVALID_TIME"),
            ({"freeCount":None},"INVALID_SPACES"),
            ({"extra":self.token,"sampleRef":self.token,"freeCount":-1},"INVALID_BODY")]:
            r=await self.c.post(ingress.PATH,json=self.event|change)
            item=self.q.get_nowait()
            self.assertEqual(r.json()["code"],code)
            self.assertEqual(item["code"],code)
            self.assertEqual(item["status"],r.status_code)
            self.assertNotIn(self.token,json.dumps(item))
            if code=="LOT_DENIED":
                self.assertEqual(item["lot"],"A02")
        self.assertIn("负数",item["reason"])
        self.assertNotIn("extra",item["body"])
        r=await self.c.post(ingress.PATH,json=self.event,headers={"X-Demo-Access":"wrong"})
        self.assertEqual(r.status_code,401)
        self.assertEqual(self.q.get_nowait()["body"],{})
        r=await self.c.post(ingress.PATH,content=b"{",headers={"content-type":"application/json"})
        self.assertEqual(r.status_code,422)
        self.assertEqual(self.q.get_nowait()["body"],{})
        with patch.object(audit,"pending",queue.Queue(1)) as full:
            full.put(1)
            with self.assertLogs("uvicorn.error",level="WARNING"):
                r=await self.c.post(ingress.PATH,json={})
            self.assertEqual(r.json(),dict(success=False,code="INVALID_BODY",sampleRef=None))

    async def test_rollover_and_read(self):
        item=audit.describe(b'{"siteRef":"A02"}',True,403,"LOT_DENIED")
        def bounds(db,name):
            return db.execute(f"SELECT count(*),min(seq),max(seq) FROM {name}.errors").fetchone()
        for begin,end in [(1,99),(100,100),(101,101),(102,200),(201,205)]:
            with closing(open_store(self.root)) as db:
                for n in range(begin,end+1):
                    append(db,item)
                self.assertEqual(bounds(db,"main"),(min(end,100),max(1,end-99),end))
                last=end//100*100
                self.assertEqual(bounds(db,"batch"),(100,last-99,last) if last else (0,None,None))
        with patch.multiple(web,production=True,ERROR_DB=self.root/"recent.sqlite"):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web.app),
                                         base_url="http://127.0.0.1") as c:
                self.assertEqual((await c.get("/demo/errors")).status_code,401)
                with patch.object(web,"active",return_value=True):
                    d=(await c.get("/demo/errors?lot=A02&code=LOT_DENIED&page=10")).json()
                    self.assertEqual(d["total"],100)
                    self.assertEqual(d["rows"][-1]["seq"],106)
                    self.assertEqual((await c.get("/demo/errors?page=11")).status_code,422)
                    self.assertEqual((await c.get("/demo/errors?lot=A01")).json()["total"],0)
                    self.assertEqual((await c.get("/demo/errors?end=2020-01-01T00:00")).json()["total"],0)

    async def test_writer(self):
        with patch.object(audit,"ROOT",self.root):
            self.q.put(audit.describe(b"",False,401,"UNAUTHORIZED"))
            self.q.put(None)
            audit.writer()
        with closing(sqlite3.connect(self.root/"recent.sqlite")) as db:
            self.assertEqual(db.execute("SELECT code FROM errors").fetchone()[0],"UNAUTHORIZED")
