"""Synthetic recovery and retention, never connects to vendor, server or production paths."""
from contextlib import closing,redirect_stdout
from datetime import datetime,UTC,timedelta
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
import sqlite3
import tempfile
import threading
import unittest

import backup_inbox as b
import backup_watch as watch
import runtime_monitor as monitor
import publication_retention as history
from lot_preview.field import FieldLab,Template,FieldStyle
from lot_preview.publisher import Publisher
from lot_preview.display import blank

NOW=datetime(2024,6,26,9,tzinfo=UTC)


class Fixture:
    def __init__(self,base):
        self.root=base/"points"/"points-v2"
        self.root.mkdir(parents=True,mode=0o700)
        self.path=base/"publication.sqlite"
        self.lab=FieldLab(SimpleNamespace(lock=threading.RLock()),self.path)
        self.publisher=Publisher(self.lab)
        self.version=base/"version"
        self.proof=base/"publication"
        self.sources=dict(publication=self.path)
        self.t=NOW
        with closing(self.lab.connect()) as db,db:
            p=blank()
            p.update(template=FieldStyle().model_dump(),sendEnabled=True,hold=True)
            self.lab.persist(db,"100",p,"save")
        self.template(1)

    def template(self,n):
        return self.lab.save_template(Template(name="template-"+str(n),style=FieldStyle(),tested=True))

    def add(self,n,result="success",age=0):
        at=(self.t-timedelta(days=age)).isoformat()
        with closing(self.lab.connect()) as db,db:
            first=db.execute("SELECT coalesce(max(id),0)+1 FROM tasks").fetchone()[0]
            keys=range(first,first+n)
            db.executemany("""INSERT INTO tasks(id,at,screen,lot,origin,digits,result,config,finished)
                VALUES(?,?,'SIM-100','A01','auto','0',?,'{}',?)""",
                ((i,at,result,None if result=="waiting" else at) for i in keys))
            db.executemany("""INSERT INTO delivery VALUES(?,'100',?,'["A01",1,"0"]')""",((i,str(i)) for i in keys))
            db.executemany("INSERT INTO delivery_log VALUES(?,?,?)",((at,i,result) for i in keys))
            if result=="waiting":
                db.execute("UPDATE profiles SET data=json_set(data,'$.pending',?)",(first,))

    def backup(self,kind="daily",apply=True,free=100*b.G):
        with redirect_stdout(StringIO()):
            b.run(self.root,self.sources,kind,lambda:self.t,lambda _:free,apply,self.version)
        return json.loads((self.root/"manifest.json").read_text())


class PublicationRecovery(unittest.TestCase):
    def setUp(self):
        self.f=Fixture(Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd()))))

    def test_rotation_and_versions(self):
        f=self.f
        for i in range(35):
            f.t+=timedelta(days=1)
            rows=f.backup()
        for label,n in (("daily",5),("weekly",3),("protected",2)):
            self.assertEqual(sum(label in r["refs"] for r in rows),n)
        for i in range(2,25):
            f.template(i)
            f.t+=timedelta(seconds=30)
            rows=f.backup("change")
        self.assertEqual(sum("version" in r["refs"] for r in rows),12)
        self.assertEqual(rows,f.backup("change"))
        f.add(2)
        self.assertEqual(rows,f.backup("change"))
        with closing(f.lab.connect()) as db,db:
            db.execute("UPDATE tasks SET note='note' WHERE id=1")
        f.t+=timedelta(minutes=1)
        self.assertGreater(f.backup("change")[0]["water"],rows[0]["water"])

    def test_restore(self):
        f=self.f
        f.add(14)
        f.add(2,"failed")
        f.add(1,"waiting")
        rows=f.backup()
        with b.ro(f.root/rows[0]["file"]) as src,closing(sqlite3.connect(":memory:")) as copy,b.ro(f.path) as live:
            src.backup(copy)
            b.verify(copy,"publication")
            for name in ["profiles","tasks","delivery","delivery_log","field_log","display_templates","publication_changes"]:
                sql="SELECT * FROM "+name
                self.assertEqual(copy.execute(sql).fetchall(),live.execute(sql).fetchall())
        self.assertEqual(monitor.publication_counts(f.path)["publish_pending"],1)
        self.assertNotIn("template-1",json.dumps(monitor.clean_point(rows[0],f.root)))

    def test_diagnostics_and_recovery_restored(self):
        f=self.f
        f.add(2,age=40)
        data=json.dumps(dict(response=dict(http=200,body='{"sno":1}'),receipt=dict(http=200,body='[{"state":3}]')))
        with closing(f.lab.connect()) as db,db:
            db.execute("UPDATE tasks SET origin='test',config=? WHERE id=1",(data,))
            db.execute("UPDATE profiles SET data=json_set(data,'$.retryUsed',1)")
        f.backup("change")
        point=f.backup()[0]
        with b.ro(f.root/point["file"]) as src,closing(sqlite3.connect(":memory:")) as restored:
            src.backup(restored)
            b.verify(restored,"publication")
            self.assertEqual(restored.execute("select config from tasks where id=1").fetchone()[0],data)
            self.assertEqual(restored.execute("select json_extract(data,'$.retryUsed') from profiles").fetchone()[0],1)
        self.assertEqual(history.rotate(f.path,f.proof,"published",f.t,root=f.root),(0,0))

    def test_fails_closed(self):
        f=self.f
        f.add(2)
        point=f.backup()[0]
        f.t+=timedelta(days=1)
        with self.assertRaises(RuntimeError):
            f.backup(free=b.policy.RESERVE)
        with closing(f.lab.connect()) as db,db:
            db.execute("DELETE FROM delivery WHERE task=1")
        with self.assertRaises(RuntimeError):
            f.backup()
        self.assertEqual(b.digest(f.root/point["file"]),point["file"][-71:-7])
        self.assertTrue((f.root/"daily.error").exists())
        with self.assertRaises(RuntimeError):
            history.rotate(f.path,f.proof,"published",f.t,True,root=f.root)

    def test_missing_and_corrupted_points_stop_rotation(self):
        f=self.f
        f.add(3,age=40)
        f.backup("change")
        f.t+=timedelta(seconds=1)
        points=f.backup()
        daily=f.root/points[0]["file"]
        data=daily.read_bytes()
        other=daily.with_suffix(".unavailable")
        daily.rename(other)
        with self.assertRaises(RuntimeError):
            history.drain(f.path,f.proof,True,f.t,root=f.root)
        other.rename(daily)
        self.assertEqual(history.rotate(f.path,f.proof,"published",f.t,root=f.root),(2,0))
        old=daily.stat()
        daily.write_bytes(data[:-1]+bytes([data[-1]^1]))
        os.utime(daily,ns=(old.st_atime_ns,old.st_mtime_ns))
        with self.assertRaisesRegex(RuntimeError,"point changed"):
            history.rotate(f.path,f.proof,"published",f.t,True,root=f.root)
        with b.ro(f.path) as db:
            self.assertEqual(db.execute("select count(*) from tasks").fetchone()[0],3)

    def test_incomplete_manifest_or_backup_aborts(self):
        f=self.f
        f.add(3,age=40)
        f.backup("change")
        f.t+=timedelta(seconds=1)
        rows=f.backup()
        def clean():
            history.drain(f.path,f.proof,True,f.t,root=f.root)
        with self.assertRaises(RuntimeError):
            (f.root/"publication.partial").touch()
            clean()
        (f.root/"publication.partial").unlink()
        rows[0]["last_task"]+=1
        (f.root/"manifest.json").write_text(json.dumps(rows))
        with self.assertRaises(RuntimeError):
            clean()
        with b.ro(f.path) as db:
            self.assertEqual(db.execute("select count(*) from tasks").fetchone()[0],3)

    def test_receipt_mismatch_and_conflict(self):
        f=self.f
        f.add(3,age=40)
        f.backup("change")
        f.t+=timedelta(seconds=1)
        f.backup()
        def clean():
            return history.rotate(f.path,f.proof,"published",f.t,True,root=f.root)
        with b.lock(f.root):
            with self.assertRaises(OSError):
                clean()
        ack=json.loads(f.proof.read_text())
        ack["daily"]["last_task"]+=1
        f.proof.write_text(json.dumps(ack))
        with self.assertRaises(RuntimeError):
            clean()
        ack["daily"]["last_task"]-=1
        f.proof.write_text(json.dumps(ack))
        with b.ro(f.path) as db:
            self.assertEqual(db.execute("select count(*) from tasks").fetchone()[0],3)
        self.assertEqual(clean(),(2,2))

    def test_history_protects_pending_latest_and_live_settings(self):
        f=self.f
        f.add(504,age=45)
        f.add(4,"offline",age=40)
        f.add(1,"waiting",age=35)
        f.backup("change")
        f.t+=timedelta(seconds=2)
        f.backup()
        self.assertEqual(history.rotate(f.path,f.proof,"published",f.t,root=f.root),(503,0))
        self.assertEqual(history.rotate(f.path,f.proof,"published",f.t,True,root=f.root),(500,500))
        with redirect_stdout(StringIO()):
            history.drain(f.path,f.proof,True,f.t,root=f.root)
        with b.ro(f.path) as db:
            self.assertEqual(db.execute("SELECT id FROM tasks ORDER BY id").fetchall(),[(504,),(508,),(509,)])
            self.assertEqual(db.execute("SELECT count(*) FROM delivery_log").fetchone(),(3,))
            self.assertEqual(db.execute("SELECT json_extract(data,'$.sendEnabled') FROM profiles").fetchone(),(1,))
            b.verify(db,"publication")
        self.assertTrue(f.lab.templates()[0]["tested"])
        with self.assertRaises(RuntimeError):
            history.rotate(f.path,f.proof,"published",f.t+timedelta(hours=27),True,root=f.root)

    def test_version_events_and_action_cleanup(self):
        f=self.f
        first=f.backup("change")[0]["water"]
        with closing(f.lab.connect()) as db,db:
            db.execute("DELETE FROM display_templates")
            db.execute("UPDATE profiles SET data=json_set(data,'$.sendEnabled',0)")
            db.execute("INSERT INTO field_log(at,screen,action) VALUES(?,?,'device-off')",(f.t.isoformat(),"100"))
            db.execute("INSERT INTO delivery_log VALUES(?,NULL,'sandbox:off')",((f.t-timedelta(days=65)).isoformat(),))
        f.t+=timedelta(seconds=30)
        self.assertEqual(f.backup()[0]["water"],first+2)
        self.assertEqual(history.rotate(f.path,f.proof,"publish_actions",f.t,True,root=f.root),(1,1))
        f.template(3)
        with self.assertRaises(RuntimeError):
            history.rotate(f.path,f.proof,"published",f.t,True,root=f.root)
        f.t+=timedelta(seconds=31)
        f.backup("change")
        f.t+=timedelta(days=1)
        with self.assertRaises(RuntimeError):
            f.backup(free=b.policy.RESERVE)
        with self.assertRaises(RuntimeError):
            history.rotate(f.path,f.proof,"published",f.t,True,root=f.root)

    def test_manual_success_cannot_displace_auto(self):
        f=self.f
        f.add(3,age=40)
        with closing(f.lab.connect()) as db,db:
            db.execute("UPDATE tasks SET origin='test' WHERE id=3")
        f.backup("change")
        f.backup()
        self.assertEqual(history.rotate(f.path,f.proof,"published",f.t,True,root=f.root),(1,1))
        with b.ro(f.path) as db:
            self.assertEqual(db.execute("SELECT id FROM tasks ORDER BY id").fetchall(),[(2,),(3,)])

    def test_caps(self):
        f=self.f
        f.add(10003)
        f.add(1002,"failed")
        f.backup("change")
        f.t+=timedelta(seconds=1)
        f.backup()
        self.assertEqual(history.rotate(f.path,f.proof,"published",f.t,root=f.root),(3,0))
        self.assertEqual(history.rotate(f.path,f.proof,"publish_errors",f.t,root=f.root),(2,0))

    def test_pending_alert(self):
        f=self.f
        f.backup()
        f.template(2)
        with b.ro(f.path) as db:
            at=datetime.fromisoformat(db.execute("SELECT at FROM publication_changes ORDER BY revision DESC LIMIT 1").fetchone()[0])
        for minutes,due in [(45,False),(46,True)]:
            report,errors=watch.inspect(f.root,f.sources,at+timedelta(minutes=minutes),80*b.G,None,0,f.path.parent/"unused")
            self.assertEqual("publication pending" in errors,due)
            self.assertIn("publication_pending",report)
        with self.assertRaises(RuntimeError):
            b.plan(b.inventory(f.root),1)
