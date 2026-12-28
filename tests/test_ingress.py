import secrets
import os
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

import httpx
import ingress


class PushTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.secret = secrets.token_hex(16)
        self.path = tmp + "/inbox.sqlite"
        self.enterContext(patch.dict(os.environ, PARKBEAM_DEMO_AUTH="api_key", PARKBEAM_DEMO_TOKEN=self.secret, PARKBEAM_DEMO_LOTS="A01,A02", PARKBEAM_DEMO_DB=self.path))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=ingress.app), base_url="http://mock.invalid",
            headers={"X-Demo-Access": self.secret}, trust_env=False))

    async def send(self, **updates):
        body = dict(sampleRef="a", siteRef="A01", status="OPEN", freeCount=0,
                    sampleTime="2026-01-02T12:00:00+08:00")
        body.update(updates)
        return await self.client.post(ingress.PATH, json=body)


    async def test_commit_retry(self):
        first = (await self.send()).json()
        self.assertTrue(first["success"])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("select id from latest").fetchone(), ("a",))
        self.assertEqual((await self.send()).json(), dict(first, duplicate=True))
        self.assertEqual((await self.send(freeCount=1)).status_code, 409)
        self.assertEqual((await self.send(sampleRef="b")).status_code, 409)

    async def test_delta_order(self):
        await self.send()
        await self.send(sampleRef="b", siteRef="A02", status="UNKNOWN", freeCount=None)
        old = await self.send(sampleRef="c", sampleTime="2026-01-01T12:00:00Z")
        self.assertEqual(old.json()["result"], "STALE")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("select id from latest order by lot").fetchall(), [("a",), ("b",)])

    async def test_switch_auth(self):
        self.client.headers["X-Demo-Access"] = "wrong"
        self.client.headers["Authorization"] = "Bearer " + self.secret
        self.assertEqual((await self.send()).status_code, 401)
        os.environ["PARKBEAM_DEMO_AUTH"] = "bearer"
        self.assertEqual((await self.send()).status_code, 200)
        os.environ["PARKBEAM_DEMO_AUTH"] = "none"
        self.assertEqual((await self.send()).status_code, 503)

    async def test_failures(self):
        for v in [-1, None, True, "0"]:
            self.assertEqual((await self.send(freeCount=v)).status_code, 422)
        self.assertEqual((await self.send(siteRef="003")).status_code, 403)
        self.assertEqual((await self.send(sampleTime="2026-01-01")).status_code, 422)
        os.environ["PARKBEAM_DEMO_DB"] = self.path + "/missing"
        self.assertEqual((await self.send()).status_code, 503)
        self.client.headers.clear()
        self.assertEqual((await self.send()).status_code, 401)
