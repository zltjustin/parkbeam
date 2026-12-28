"""Exercise the sample app in process. No web server, external traffic or stored account."""
import secrets
import unittest
from fastapi.testclient import TestClient
from lot_preview.server import app


class LocalPreview(unittest.TestCase):
    def test_local_session(self):
        with TestClient(app, base_url="http://localhost") as client:
            self.assertEqual(client.get("/").status_code, 200)
            for path in ("receive.js","lots.js","screens.js","display.css","display.js"):
                self.assertEqual(client.get("/"+path).status_code,200,path)
            self.assertEqual(client.get("/demo/data").status_code,401)
            client.headers["X-Demo-UI"]="1"
            form={"user":secrets.token_hex(6),"password":secrets.token_hex(16),"setup":True}
            res=client.post("/demo/login",json=form)
            self.assertEqual(res.status_code,200,res.text)
            for path in ("data","lots","screens","panels/state","panels/records"):
                r=client.get("/demo/"+path)
                self.assertEqual(r.status_code,200,path)
            r=client.post("/demo/simulate",json={"id":"A01","spaces":35,"status":"OPEN"})
            self.assertEqual(r.status_code,200,r.text)
            client.post("/demo/logout")
            self.assertEqual(client.get("/demo/screens").status_code,401)
