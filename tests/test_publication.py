import json
import subprocess
import sys
from urllib.parse import parse_qs
from lot_preview.publish_lock import Owner, SharedLock, owner_live
from contextlib import closing
from datetime import UTC,datetime,timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException,FastAPI
from fastapi.testclient import TestClient
from lot_preview.publish_app import mount, PREFIX
import time
import lot_registry
import screen_registry
import receive_snapshot
from lot_preview.field import FieldLab, FieldStyle, Setting, Ref, DeviceSwitch, Template
from lot_preview.publish_data import first_install
from lot_preview.publisher import Publisher, target_value, AUTO_INTERVAL


class DashboardSummary(unittest.TestCase):
    def test_beijing_hours_and_exclusions(self):
        from lot_preview.publish_app import dashboard_summary
        now=datetime(2024,6,28,16,15,tzinfo=UTC)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"isolated.db"
            with closing(sqlite3.connect(path)) as db,db:
                db.executescript("""
                    CREATE TABLE production_events(received,lot,outcome);
                    CREATE TABLE tasks(at,screen,result);
                """)
                for ago,result in [(0,"success"),(5,"failed"),(10,"cancelled"),(16,"success"),(1441,"offline")]:
                    at=(now-timedelta(minutes=ago)).isoformat(timespec="microseconds")
                    db.execute("INSERT INTO production_events VALUES(?,?,?)",(at,"A01","ACCEPTED"))
                    db.execute("INSERT INTO tasks VALUES(?,?,?)",(at,"123",result))
            result=dashboard_summary(path,path,now)
            self.assertEqual(len(result["hours"]),24)
            self.assertEqual(result["hours"][-1],dict(hour="00",received=3,sent=2))
            self.assertEqual(sum(x["sent"] for x in result["hours"]),3)
            self.assertEqual(result["results"],{"success":1,"failed":1})


class OutageHistory(unittest.TestCase):
    def test_latest_overlap(self):
        now=datetime(2024,6,28,12,tzinfo=UTC)
        def ago(days):
            return (now-timedelta(days=days)).isoformat()
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE outages(seq INTEGER PRIMARY KEY,screen,started,ended,gap)")
            db.executemany("INSERT INTO outages(screen,started,ended,gap) VALUES(?,?,?,?)",[
                ("old",ago(35),ago(31),0),("open",ago(45),None,0),
                ("back",ago(2),ago(1),1),("back",ago(9),ago(8),0),
                ("edge",ago(31),ago(30),0),("future",ago(-1),None,0)])
            rows=screen_registry.recent_outages(db,now)
            self.assertEqual(set(rows),{"back","open","edge"})
            self.assertEqual(rows["back"],dict(started=ago(2),ended=ago(1),gap=True))
            self.assertIsNone(rows["open"]["ended"])


class CapacityProtection(unittest.TestCase):
    def test_capacity_recovery(self):
        target=dict(lot="003",generation=1)
        lot=dict(enabled=True,status="OPEN",capacity=160)
        for n,expected in [(160,"160"),(161,None),(999,None),(120,"120"),(0,"0")]:
            lot["spaces"]=n
            self.assertEqual(target_value(target,{"003":lot}),None if expected is None else ["003",1,expected])
        lot.update(status="CLOSED",spaces=None)
        self.assertEqual(target_value(target,{"003":lot}),["003",1,"0"])
        lot.update(status="OPEN",capacity=None,spaces=161)
        self.assertEqual(target_value(target,{"003":lot}),["003",1,"161"])


from lot_preview.publish_vendor import packet
from lot_preview.registry import Catalogue as Samples


class Sink:
    def __init__(self):
        self.sent=[]
        self.answer="success"

    def login(self):
        pass

    def submit(self,kind,message):
        self.sent.append(message["value"])
        return str(len(self.sent))

    def query(self,k,sno):
        return self.answer


class Publishing(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.c=lot_registry.Catalogue.initialize(root,{"A01":"test"})
        self.c.events=root/"snapshot"
        self.c.publish_status=root/"status"
        self.source=root/"events"
        self.k="900001"
        with closing(sqlite3.connect(self.c.path)) as db,db:
            screen_registry.initialize(db)
            db.execute("INSERT INTO screens VALUES(?,'','','',1,0)",(self.k,))
            db.execute("INSERT INTO bindings VALUES(?,'A01')",(self.k,))
        self.assertEqual(first_install(self.c),1)
        with closing(sqlite3.connect(self.c.publish_status)) as db,db:
            db.executescript("CREATE TABLE sync(id,success,failed); CREATE TABLE trusted(id,at,states);")
            now=lot_registry.stamp()
            db.execute("INSERT INTO sync VALUES(1,?,NULL)",(now,))
            db.execute("INSERT INTO trusted VALUES(1,?,?)",(now,json.dumps({self.k:1})))
        with closing(sqlite3.connect(self.source)) as db:
            db.executescript("""
                CREATE TABLE samples(id TEXT PRIMARY KEY,lot TEXT,observed TEXT,body TEXT,received TEXT,outcome TEXT);
                CREATE VIEW production_events AS SELECT rowid AS rowid,* FROM samples;
                CREATE TABLE latest(lot TEXT PRIMARY KEY,observed TEXT,id TEXT);
            """)
        self.event(28)
        self.sink=Sink()
        self.lab=FieldLab(self.c,root/"publication.sqlite")
        self.pub=Publisher(self.lab,self.sink)
        self.now=time.time()
        self.pub.clock=lambda:self.now
        self.device(True)

    def configuration(self,**options):
        from lot_preview.publish_app import DisplayBatch
        args=dict(style=FieldStyle(),targets=[self.ref()],epoch=self.pub.epoch,allow_mismatch=True)
        return self.pub.configure(DisplayBatch(**(args|options)))

    def test_batch_style_save_and_republish(self):
        self.bind()
        self.enable()
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])
        with self.assertRaises(HTTPException):
            self.configuration()
        self.now+=4
        self.pub.poll()
        self.assertEqual(self.configuration(),dict(count=1,changed=1,queued=0))
        self.assertEqual(self.configuration(source=self.ref())["changed"],0)
        self.now+=AUTO_INTERVAL+1
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])
        self.assertEqual(self.configuration(publish=True)["queued"],1)
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","28"])
        self.now+=4
        self.pub.poll()
        self.configuration(publish=True)
        self.event(30)
        self.pub.cycle()
        self.assertEqual(len(self.sink.sent),2)
        self.now+=AUTO_INTERVAL+1
        self.pub.cycle()
        self.assertEqual(self.sink.sent[-1],"30")

    def test_batch_style_atomic_guards(self):
        self.bind()
        first=self.ref()
        for args in [dict(publish=True),dict(template_id=90),dict(style=FieldStyle(size=22)),
                     dict(allow_mismatch=False),dict(targets=[first,first]),
                     dict(targets=[first,dict(first,screen="999")])]:
            with self.assertRaises(HTTPException):
                self.configuration(**args)
            self.assertEqual(self.ref(),first)
        self.enable()
        self.device(False)
        with self.assertRaises(HTTPException):
            self.configuration(publish=True)
        self.device(True)
        self.lock("reserve")
        with self.assertRaises(HTTPException):
            self.configuration()
        self.assertFalse(self.sink.sent)

    def test_batch_first_publish_and_source_checks(self):
        self.bind()
        self.enable()
        style=FieldStyle(size=22)
        tid=self.lab.save_template(Template(name="22",style=style))["id"]
        with self.assertRaises(HTTPException):
            self.configuration(template_id=tid)
        with self.assertRaises(HTTPException):
            self.configuration(publish=True,epoch="old")
        self.assertEqual(self.configuration(style=style,template_id=tid,publish=True)["queued"],1)
        self.assertFalse(self.sink.sent)
        with self.assertRaises(HTTPException):
            self.configuration()
        self.event(None,"CLOSED")
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["0"])
        self.pub.cycle()
        self.event(45)
        with closing(sqlite3.connect(self.c.path)) as db,db:
            db.execute("UPDATE lots SET capacity=44")
        with self.assertRaises(HTTPException):
            self.configuration(publish=True)
        self.assertEqual(self.lab.state()["targets"][self.k]["profile"]["template"]["size"],22)

    def test_monitor_trusted_online_status(self):
        def read():
            t=self.lab.state()["targets"][self.k]
            return t["online"],t["offline"]
        self.assertEqual(read(),(True,False))
        with closing(sqlite3.connect(self.c.publish_status)) as db,db:
            db.execute("UPDATE trusted SET states=?",(json.dumps({self.k:0}),))
        self.assertEqual(read(),(False,True))
        with closing(sqlite3.connect(self.c.publish_status)) as db,db:
            db.execute("UPDATE sync SET failed=success")
        self.assertEqual(read(),(None,True))

    def test_database_links(self):
        import relationships
        files=dict(config=self.c.path,status=self.c.publish_status,publication=self.lab.path)
        with closing(sqlite3.connect(self.c.publish_status)) as db,db:
            db.executescript("CREATE TABLE status(id,online);CREATE TABLE outages(screen,ended);")
            with closing(sqlite3.connect(self.c.path)) as cfg:
                states={k:1 for k, in cfg.execute("SELECT id FROM screens WHERE deleted=0")}
            db.executemany("INSERT INTO status VALUES(?,?)",states.items())
            db.execute("UPDATE trusted SET states=?",(json.dumps(states),))
        self.assertEqual(sum(relationships.inspect(files).values()),0)
        with closing(sqlite3.connect(self.c.publish_status)) as db,db:
            db.execute("UPDATE status SET online=0 WHERE id=?",(self.k,))
        with closing(self.lab.connect()) as db,db:
            db.execute("INSERT INTO profiles(screen,data) VALUES('SIM-999999','{}')")
            db.execute("UPDATE profiles SET data=json_set(data,'$.pending',21) WHERE screen='SIM-999999'")
        counts=relationships.inspect(files)
        for key in ("pending","baseline","profile","outages"):
            self.assertEqual(counts[key],1)
        self.assertIsNone(relationships.report({})["counts"])

    def device(self,enabled):
        self.lab.switch_devices(DeviceSwitch(enabled=enabled,targets=[Ref(**self.ref())]))

    def event(self,n,status="OPEN"):
        with closing(sqlite3.connect(self.source)) as db,db:
            Samples._record(db,"A01",status,n,datetime.now(UTC))
        receive_snapshot.capture(self.source,self.c.events,"active",pause=0,rotate=True)

    def bind(self):
        with closing(sqlite3.connect(self.c.path)) as db,db:
            db.execute("DELETE FROM bindings WHERE screen=?",(self.k,))
            db.execute("INSERT INTO bindings VALUES(?,'A01')",(self.k,))
            db.execute("UPDATE screens SET version=version+1 WHERE id=?",(self.k,))
        self.assertEqual(first_install(self.c),0)

    def ref(self):
        t=self.lab.state()["targets"][self.k]
        return dict(screen=self.k,binding=t["binding"],revision=t["profile"]["revision"])

    def lock(self,action):
        self.lab.update(Ref(**self.ref()),action)

    def enable(self):
        self.pub.switch(True,self.pub.epoch)






    def test_submission_fence(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        self.bind()
        self.enable()
        original=self.pub._submit
        for manual,device in [(False,False),(True,True),(True,False),(False,True)]:
            if manual:
                self.lock("reserve")
                item=Setting(**self.ref(),style=FieldStyle(),digits="135")
                ticket=self.pub.prepare(item,"s")["ticket"]
            arrived,release=Event(),Event()
            def pause(*args):
                arrived.set()
                assert release.wait(6)
                return original(*args)
            self.now+=25
            with patch.object(self.pub,"_submit",pause),ThreadPoolExecutor(1) as pool:
                future=pool.submit(self.pub.manual,self.k,ticket,"s") if manual else pool.submit(self.pub.cycle)
                try:
                    self.assertTrue(arrived.wait(4))
                    if device:
                        self.device(False)
                        self.device(True)
                    else:
                        self.pub.switch(False,self.pub.epoch)
                        self.enable()
                finally:
                    release.set()
                future.result(timeout=5)
            self.assertFalse(self.sink.sent)
            self.assertEqual(self.lab.records()["rows"][0]["result"],"cancelled")
            if manual:self.lock("release")
            self.assertFalse(self.lab.busy(self.k))

    def test_stop_waits_for_submission(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        self.bind()
        self.enable()
        entered,release=Event(),Event()
        def pause(*args):
            entered.set()
            assert release.wait(6)
            return "1"
        with patch.object(self.sink,"submit",pause),ThreadPoolExecutor(2) as pool:
            f=pool.submit(self.pub.cycle)
            self.assertTrue(entered.wait(4))
            off=pool.submit(self.pub.switch,False,self.pub.epoch)
            try:
                time.sleep(.05)
                self.assertFalse(off.done())
            finally:
                release.set()
            f.result(timeout=5)
            self.assertFalse(off.result(timeout=5)["live"])
        self.pub.cycle()
        self.assertEqual(self.lab.records()["rows"][0]["result"],"success")

    def test_receipt_retry_only(self):
        self.bind()
        self.enable()
        self.pub.cycle()
        with patch.object(self.sink,"query",side_effect=[TimeoutError(),"invalid","success"]) as query:
            for i in range(3):
                self.pub.next_poll.clear()
                self.pub.cycle()
                self.assertEqual(self.pub.health.poll_failed,i<2)
                self.assertEqual(self.lab.busy(self.k),i<2)
            self.assertEqual(len(set(c.args for c in query.call_args_list)),1)
        self.assertEqual(self.sink.sent,["28"])
        self.assertEqual(self.lab.records()["rows"][0]["result"],"success")

    def test_oversize_recovers(self):
        self.bind()
        self.enable()
        self.event(12345)
        with patch.object(self.sink,"login") as login:
            self.pub.cycle()
            self.assertTrue(self.lab.state()["targets"][self.k]["blockedStyle"])
            self.assertEqual(self.pub.health.report()["due"],0)
            login.assert_not_called()
        self.event(12)
        self.pub.cycle()
        self.pub.cycle()
        self.assertFalse(self.pub.fault)
        self.assertEqual(self.sink.sent,["12"])


    def test_login_gate(self):
        with patch.object(self.sink,"login",side_effect=TimeoutError):
            with self.assertRaises(HTTPException):
                self.enable()
        self.assertFalse(self.pub.live)
        self.assertTrue(self.pub.halted)
        self.assertFalse(self.sink.sent)

    def trusted_update(self,online=True,restore=False):
        with closing(sqlite3.connect(self.c.publish_status)) as db,db:
            at=lot_registry.stamp()
            db.execute("update sync set success=?",(at,))
            db.execute("update trusted set at=?,states=?",(at,json.dumps({self.k:int(online)})))
            if restore:
                db.execute("create table if not exists outages(screen,ended)")
                db.execute("insert into outages values(?,?)",(self.k,at))

    def test_one_recovery_per_event(self):
        self.bind()
        self.enable()
        self.pub.cycle()
        self.pub.cycle()
        self.trusted_update(False)
        self.pub.cycle()
        self.trusted_update(True,True)
        self.now+=AUTO_INTERVAL-1
        self.pub.cycle()
        self.assertEqual(len(self.sink.sent),1)
        self.now+=1
        self.pub.cycle()
        self.pub.cycle()
        self.now+=AUTO_INTERVAL
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","28"])
        self.device(False)
        self.device(True)
        self.pub.cycle()
        self.pub.cycle()
        self.lock("reserve")
        self.lock("release")
        self.now+=AUTO_INTERVAL
        self.pub.cycle()
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"]*4)
        self.assertEqual(self.pub.health.report()["recoveryCount"],3)

    def test_failed_one_fresh_sync_unknown_no_replay(self):
        self.bind()
        self.enable()
        self.sink.answer="failed"
        self.pub.cycle()
        self.pub.cycle()
        self.now+=AUTO_INTERVAL
        self.pub.cycle()
        self.assertEqual(len(self.sink.sent),1)
        for _ in range(3):
            time.sleep(.002)
            self.trusted_update()
            self.now+=AUTO_INTERVAL+1
            self.pub.cycle()
            self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","28"])
        self.event(18)
        with patch.object(self.sink,"submit",side_effect=TimeoutError) as send:
            self.pub.cycle()
            self.pub.switch(False,self.pub.epoch)
            self.enable()
            self.device(False)
            self.device(True)
            self.trusted_update(True,True)
            self.now+=30
            self.pub.cycle()
            send.assert_called_once()
        self.event(None,"CLOSED")
        self.pub.cycle()
        self.assertEqual(self.sink.sent[-1],"0")

    def test_bind_batch_guards_and_generation(self):
        from lot_preview.publish_app import bind_batch,BindingBatch
        (self.c.path.parent/"enabled").touch()
        ids=list(self.lab.state()["targets"])[:2]
        def batch(lot):
            data=self.lab.state()
            refs=[Ref(screen=k,binding=data["targets"][k]["binding"],
                      revision=data["targets"][k]["profile"]["revision"]) for k in ids]
            return BindingBatch(lot=lot,lotVersion=1,epoch=data["epoch"],live=data["live"],targets=refs)
        invalid=batch("A01")
        invalid.targets[-1].binding+=1
        with self.assertRaises(HTTPException):bind_batch(self.pub,invalid)
        with self.assertRaises(HTTPException):bind_batch(self.pub,batch("999"))
        with closing(sqlite3.connect(self.c.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM bindings").fetchone()[0],0)
        r=batch("A01")
        self.assertEqual(bind_batch(self.pub,r)["count"],2)
        with self.assertRaises(HTTPException):bind_batch(self.pub,r)
        self.lab.update(Ref(screen=ids[-1],binding=2,revision=0),"reserve")
        with self.assertRaises(HTTPException):bind_batch(self.pub,batch(""))
        self.assertEqual([self.lab.state()["targets"][k]["lot"] for k in ids],["A01","A01"])
        self.lab.update(batch("").targets[-1],"release")
        bind_batch(self.pub,batch(""))
        bind_batch(self.pub,batch("A01"))
        with closing(sqlite3.connect(self.c.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM actions WHERE action LIKE '屏幕批量%'").fetchone()[0],6)
            self.assertTrue(all(self.lab.state()["targets"][k]["generation"]==2 for k in ids))
        self.assertTrue(self.c.backup.exists())

    def test_monitor_queue_and_receipt(self):
        self.bind()
        self.enable()
        def report():
            return self.pub.health.report()
        self.pub.health.pulse()
        self.assertEqual(report()["due"],1)
        self.assertEqual(self.sink.sent,[])
        self.pub.cycle()
        self.assertEqual(report()["waiting"],1)
        self.pub.cycle()
        self.event(26)
        r=report()
        self.assertEqual((r["success"],r["errors"],r["waiting"],r["cooling"]),(1,0,0,1))
        self.assertTrue(r["query"] and r["scan"])
        self.assertEqual(self.sink.sent,["28"])
        self.now+=AUTO_INTERVAL+1
        self.pub.cycle()
        self.pub.switch(False,self.pub.epoch)
        self.sink.answer="timeout"
        self.pub.cycle()
        r=report()
        self.assertEqual((r["live"],r["errors"],r["timeout"],r["state"]),(False,1,1,"running"))
        with closing(self.lab.connect()) as db,db:
            db.execute("UPDATE tasks SET finished='2000-01-01T16:00:00+00:00'")
        self.assertEqual(report()["success"],0)

    def test_health_without_statistics(self):
        self.pub.health.pulse()
        with patch.object(self.lab,"sources",side_effect=sqlite3.OperationalError()):
            r=self.pub.health.report()
        self.assertTrue(r["countsUnavailable"])
        self.assertNotIn("waiting",r)
        self.assertEqual(r["state"],"running")

    def test_monitor_dead_stale_fault(self):
        h=self.pub.health
        h.beat="2020-01-01T00:00:00+00:00"
        self.assertEqual(h.status()["state"],"stale")
        self.enable()
        with patch.object(self.pub,"cycle",side_effect=RuntimeError()),patch.object(self.pub.wake,"wait",side_effect=lambda _:self.pub.stop.set()):
            self.pub.run()
        self.assertEqual(h.status()["state"],"halted")
        self.assertFalse(self.pub.live)
        self.enable()
        self.assertEqual(h.status()["state"],"running")
        h.stopped=True
        self.assertEqual(h.status()["state"],"stopped")

    def test_first_bind_status_changes_and_restart(self):
        self.assertEqual(self.lab.state()["targets"][self.k]["lot"],"")
        self.enable()
        self.pub.cycle()
        self.assertEqual(self.sink.sent,[])
        self.bind()
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])
        for n,status in [(28,"OPEN"),(29,"OPEN"),(None,"CLOSED"),(None,"CLOSED"),
                         (None,"UNKNOWN"),(12,"OPEN"),(0,"OPEN")]:
            self.now+=AUTO_INTERVAL
            self.event(n,status)
            self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","29","0","12","0"])
        self.bind()
        self.now+=AUTO_INTERVAL
        self.pub.cycle()
        self.assertEqual(self.sink.sent[-2:],["0","0"])
        self.pub.switch(False,self.pub.epoch)
        self.event(2)
        self.pub.cycle()
        self.assertEqual(self.sink.sent[-1],"0")
        self.event(8)
        self.now+=AUTO_INTERVAL
        self.enable()
        self.pub.cycle()
        self.assertEqual(self.sink.sent[-1],"8")
        self.assertFalse(Publisher(self.lab,self.sink).live)





    def test_single_use_manual_and_recovery(self):
        self.bind()
        self.lock("reserve")
        item=Setting(**self.ref(),style=FieldStyle(),digits="135")
        with self.assertRaises(HTTPException):
            self.pub.prepare(item,"session")
        self.enable()
        self.pub.cycle()
        self.assertFalse(self.sink.sent)
        token=self.pub.prepare(item,"session")["ticket"]
        with self.assertRaises(HTTPException):
            self.pub.manual(self.k,token,"other")
        self.pub.manual(self.k,token,"session")
        with self.assertRaises(HTTPException):
            self.pub.manual(self.k,token,"session")
        with self.assertRaises(HTTPException):
            self.lock("release")
        self.event(4)
        self.pub.cycle()
        self.event(6)
        self.lock("release")
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["135","6"])

    def test_lost_reply_and_offline(self):
        self.bind()
        self.enable()
        self.sink.answer="waiting"
        self.pub.cycle()
        self.event(2)
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])
        self.pub.next_poll.clear()
        self.sink.answer="offline"
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])
        self.assertFalse(self.lab.busy(self.k))
        self.now+=AUTO_INTERVAL
        with patch.object(self.sink,"submit",side_effect=TimeoutError) as submit:
            self.pub.cycle()
            self.assertTrue(self.pub.live)
            self.now+=25
            self.pub.cycle()
            submit.assert_called_once()
        self.assertFalse(self.lab.busy(self.k))
        self.event(5)
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","5"])
        self.assertEqual(self.lab.records()["rows"][1]["result"],"unknown")

    def test_interval_and_manual(self):
        self.bind()
        self.enable()
        self.pub.cycle()
        self.pub.cycle()
        self.event(8)
        self.now+=AUTO_INTERVAL/2
        self.pub.cycle()
        self.event(7)
        self.now+=AUTO_INTERVAL/2-.01
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])
        self.now+=.01
        self.pub.cycle()
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","7"])
        self.lock("reserve")
        for text in ["3","4"]:
            item=Setting(**self.ref(),style=FieldStyle(),digits=text)
            token=self.pub.prepare(item,"session")["ticket"]
            self.pub.manual(self.k,token,"session")
            self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","7","3","4"])
        self.lock("release")
        self.pub.cycle()
        self.assertEqual(len(self.sink.sent),4)
        self.now+=AUTO_INTERVAL
        self.pub.cycle()
        self.assertEqual(self.sink.sent[-1],"7")

    def test_switch_cancels_ticket_and_blocks_auto(self):
        self.enable()
        self.bind()
        self.lock("reserve")
        item=Setting(**self.ref(),style=FieldStyle(),digits="9")
        token=self.pub.prepare(item,"session")["ticket"]
        self.device(False)
        with self.assertRaises(HTTPException):
            self.pub.manual(self.k,token,"session")
        self.lock("release")
        self.pub.cycle()
        self.assertFalse(self.sink.sent)
        self.device(True)
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])

    def test_batch_atomic_and_templates(self):
        self.device(False)
        ts=self.lab.state()["targets"]
        refs=[Ref(screen=k,revision=t["profile"]["revision"],binding=t["binding"]) for k,t in ts.items()]
        refs[-1].revision+=1
        with self.assertRaises(HTTPException):
            self.lab.switch_devices(DeviceSwitch(enabled=True,targets=refs))
        self.assertFalse(any(t["sendEnabled"] for t in self.lab.state()["targets"].values()))
        refs[-1].revision-=1
        self.assertEqual(self.lab.switch_devices(DeviceSwitch(enabled=True,targets=refs))["count"],len(refs))
        item=Template(name="测试模板",style=FieldStyle(size=21),tested=True)
        self.lab.save_template(item)
        with self.assertRaises(HTTPException):
            self.lab.save_template(item)
        saved=self.lab.templates()[0]
        self.assertTrue(saved["tested"])
        self.assertEqual(saved["style"]["size"],21)
        self.assertNotIn("digits",saved["style"])

    def test_restart_keeps_switch_without_replaying(self):
        path=self.c.path.parent/"persist.lock"
        self.bind()
        owner=Owner(path)
        try:
            self.pub=Publisher(self.lab,self.sink,owner=owner)
            self.pub.clock=lambda:self.now
            self.assertFalse(self.pub.live)
            self.enable()
            self.pub.cycle()
            self.assertEqual(self.sink.sent,["28"])
            original=self.pub.epoch
            owner.fd.close()
            owner=Owner(path)
            self.pub=Publisher(self.lab,self.sink,owner=owner)
            self.assertTrue(self.pub.live and owner_live(path))
            self.assertEqual(original,self.pub.epoch)
            self.pub.clock=lambda:self.now
            self.now+=AUTO_INTERVAL+1
            self.pub.cycle()
            self.assertEqual(self.sink.sent,["28"])
            self.event(22)
            self.pub.cycle()
            self.assertEqual(self.sink.sent,["28","22"])
            self.pub.switch(False,self.pub.epoch)
            owner.fd.close()
            owner=Owner(path)
            self.assertFalse(Publisher(self.lab,self.sink,owner=owner).live)
            self.assertFalse(owner_live(path))
        finally:
            owner.fd.close()

    def test_shared_gate(self):
        path=self.c.path.parent/"owner.lock"
        owner=Owner(path)
        self.pub=Publisher(self.lab,self.sink,owner=owner)
        observer=FieldLab(self.c,self.lab.path,True)
        secondary=Publisher(observer,None,observer=lambda:owner_live(path))
        try:
            self.assertFalse(observer.state()["live"])
            self.enable()
            self.assertTrue(observer.state()["live"])
            with self.assertRaises(HTTPException):
                secondary.switch(True,secondary.epoch)
            with self.assertRaises(OSError):
                Owner(path)
            code="""from pathlib import Path
import sys
from lot_preview.publish_lock import owner_live,Owner
p=Path(sys.argv[1])
assert owner_live(p)
try:
    Owner(p)
except OSError:
    pass
else:
    raise AssertionError("second publisher accepted")
"""
            subprocess.run([sys.executable,"-B","-c",code,str(path)],check=True,timeout=12)
            self.lock("reserve")
            self.assertTrue(observer.busy(self.k))
            self.pub.switch(False,self.pub.epoch)
            self.assertFalse(observer.state()["live"])
            self.enable()
        finally:
            owner.fd.close()
        self.assertFalse(observer.state()["live"])
        lock=SharedLock(self.c.path.parent/"catalogue.lock")
        try:
            with lock,lock:
                self.assertEqual(lock.depth,2)
            self.assertEqual(lock.depth,0)
        finally:
            lock.fd.close()

    def test_stale_ticket_and_timeout(self):
        self.enable()
        self.lock("reserve")
        item=Setting(**self.ref(),style=FieldStyle(),digits="0")
        token=self.pub.prepare(item,"session")["ticket"]
        self.pub.switch(False,self.pub.epoch)
        self.enable()
        with self.assertRaises(HTTPException):
            self.pub.manual(self.k,token,"session")
        self.assertFalse(self.sink.sent)
        self.lock("release")
        self.bind()
        self.pub.cycle()
        self.sink.answer="waiting"
        from datetime import timedelta
        with closing(self.lab.connect()) as db,db:
            db.execute("UPDATE tasks SET at=?",((datetime.now(UTC)-timedelta(minutes=11)).isoformat(),))
        self.pub.cycle()
        self.assertEqual(self.lab.records()["rows"][0]["result"],"timeout")
        self.assertFalse(self.lab.busy(self.k))
        self.now+=AUTO_INTERVAL
        self.pub.cycle()
        self.assertEqual(len(self.sink.sent),1)
        self.event(6)
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","6"])

    def test_restore_requires_fresh_consent(self):
        self.bind()
        self.enable()
        self.lab.update(Setting(**self.ref(),style=FieldStyle(size=18),digits="28"),"save")
        self.pub.cycle()
        self.pub.cycle()
        old=Ref(**self.ref())
        with closing(sqlite3.connect(self.c.path)) as db,db:
            db.execute("UPDATE screens SET note='new',version=version+1 WHERE id=?",(self.k,))
        self.assertTrue(self.lab.state()["targets"][self.k]["sendEnabled"])
        for n in range(2):
            with closing(sqlite3.connect(self.c.path)) as db,db:
                db.execute("DELETE FROM bindings WHERE screen=?",(self.k,))
                db.execute("UPDATE screens SET deleted=1,version=version+1 WHERE id=?",(self.k,))
                db.execute("UPDATE screens SET deleted=0,version=version+1 WHERE id=?",(self.k,))
            self.bind()
            self.now+=30
            self.pub.cycle()
            self.assertEqual(len(self.sink.sent),n+1)
            t=self.lab.state()["targets"][self.k]
            self.assertFalse(t["sendEnabled"])
            self.assertFalse(t["profile"]["sendEnabled"])
            self.assertEqual(t["profile"]["template"]["size"],18)
            self.assertEqual(self.pub.health.report()["enabled"],0)
            with self.assertRaises(HTTPException):
                self.lab.switch_devices(DeviceSwitch(enabled=True,targets=[old]))
            self.device(True)
            self.pub.cycle()
            self.pub.cycle()
            self.assertEqual(len(self.sink.sent),n+2)

    def test_reactivation_keeps_auto_interval(self):
        self.bind()
        self.enable()
        self.pub.cycle()
        self.pub.cycle()
        with closing(sqlite3.connect(self.c.path)) as db,db:
            db.execute("DELETE FROM bindings WHERE screen=?",(self.k,))
            db.execute("UPDATE screens SET deleted=1,version=version+1 WHERE id=?",(self.k,))
            db.execute("UPDATE screens SET deleted=0,version=version+1 WHERE id=?",(self.k,))
        self.bind()
        self.device(True)
        self.now+=AUTO_INTERVAL-1
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])
        self.now+=1
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","28"])

    def test_upgrade_preserves_bindings_and_existing_switch(self):
        self.bind()
        with closing(sqlite3.connect(self.c.path)) as db,db:
            db.execute("DROP TRIGGER publication_reactivated")
            db.execute("DROP TABLE publication_reactivation")
            version=db.execute("SELECT version FROM config_revision").fetchone()[0]
        self.assertEqual(first_install(self.c),0)
        self.assertEqual(first_install(self.c),0)
        with closing(sqlite3.connect(self.c.path)) as db:
            self.assertEqual(db.execute("SELECT version FROM config_revision").fetchone()[0],version+1)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],1)
        t=self.lab.state()["targets"][self.k]
        self.assertEqual(t["lot"],"A01")
        self.assertTrue(t["sendEnabled"])

    def test_submitted_without_commit_recovers_without_replay(self):
        self.bind()
        self.enable()
        with closing(self.lab.connect()) as db,db:
            db.execute("""CREATE TRIGGER reject_sno BEFORE UPDATE OF sno ON delivery
                      BEGIN SELECT raise(ABORT,'fixture'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.pub.cycle()
        self.pub.expire_pending()
        self.assertTrue(self.lab.busy(self.k))
        with closing(self.lab.connect()) as db,db:
            db.execute("DROP TRIGGER reject_sno")
            db.execute("UPDATE tasks SET at='2020-01-01T00:00:00+00:00'")
        self.assertTrue(self.pub.health.report()["overdue"])
        self.pub.expire_pending()
        self.assertFalse(self.lab.busy(self.k))
        self.assertFalse(self.pub.health.report()["overdue"])
        self.assertEqual(self.lab.records()["rows"][0]["result"],"unknown")
        self.now+=AUTO_INTERVAL+1
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])
        self.event(9)
        self.pub.cycle()
        self.pub.finish(1,self.k,"null","success")
        self.assertTrue(self.lab.busy(self.k))
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","9"])

    def test_inflight_submit_protected(self):
        self.enable()
        self.bind()
        def submit(*args):
            with closing(self.lab.connect()) as db,db:
                db.execute("UPDATE tasks SET at='2020-01-01T00:00:00+00:00'")
            self.pub.expire_pending()
            self.assertTrue(self.lab.busy(self.k))
            return "1"
        with patch.object(self.sink,"submit",side_effect=submit):
            self.pub.cycle()
        self.assertEqual(self.lab.records()["rows"][0]["result"],"waiting")
        self.pub.expire_pending()
        self.assertFalse(self.lab.busy(self.k))

    def test_no_vendor_local_expiry_and_late_receipt(self):
        self.bind()
        self.enable()
        self.pub.cycle()
        self.pub.vendor=None
        with patch.object(self.sink,"query") as query:
            self.pub.poll()
            query.assert_not_called()
        new=Publisher(self.lab)
        self.assertTrue(self.lab.busy(self.k))
        with closing(self.lab.connect()) as db,db:
            db.execute("UPDATE tasks SET at='2020-01-01T00:00:00+00:00'")
        observer=Publisher(FieldLab(self.c,self.lab.path,True),observer=lambda:False)
        observer.expire_pending()
        self.assertTrue(self.lab.busy(self.k))
        with patch.object(new.stop,"wait",side_effect=lambda _:new.stop.set()):
            new.maintain()
        self.assertFalse(self.lab.busy(self.k))
        new.finish(1,self.k,"null","success")
        self.assertEqual(self.lab.records()["rows"][0]["result"],"timeout")
        self.assertEqual(self.sink.sent,["28"])

    def test_saved_apply_latest_and_history(self):
        self.bind()
        self.enable()
        self.pub.cycle()
        self.pub.cycle()
        self.lab.update(Setting(**self.ref(),style=FieldStyle(size=18),digits="88"),"save")
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])
        self.pub.apply_version([Ref(**self.ref())],self.pub.epoch)
        self.now+=AUTO_INTERVAL-1
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])
        self.now+=1
        self.pub.cycle()
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","28"])
        t=self.lab.state()["targets"][self.k]
        self.assertEqual((t["lastSuccess"]["version"],t["lastAuto"]["applied"]),(1,1))
        self.now+=AUTO_INTERVAL+1
        self.event(9)
        self.pub.cycle()
        self.sink.answer="failed"
        self.pub.cycle()
        t=self.lab.state()["targets"][self.k]
        self.assertEqual(t["lastSuccess"]["digits"],"28")
        self.assertEqual(t["lastAuto"]["result"],"failed")
        self.lock("reserve")
        item=Setting(**self.ref(),style=FieldStyle(),digits="22")
        self.pub.manual(self.k,self.pub.prepare(item,"s")["ticket"],"s")
        self.sink.answer="success"
        self.pub.cycle()
        t=self.lab.state()["targets"][self.k]
        self.assertEqual((t["lastSuccess"]["digits"],t["lastAuto"]["digits"],t["lastTest"]["digits"]),("28","9","22"))

    def test_apply_cancellation_and_guards(self):
        self.bind()
        self.lab.update(Setting(**self.ref(),style=FieldStyle(),digits="9"),"save")
        def apply():
            return self.pub.apply_version([Ref(**self.ref())],self.pub.epoch)
        with self.assertRaises(HTTPException):apply()
        self.enable()
        self.pub.cycle()
        self.pub.cycle()
        self.lock("reserve")
        with self.assertRaises(HTTPException):apply()
        self.lock("release")
        self.device(False)
        with self.assertRaises(HTTPException):apply()
        self.device(True)
        apply()
        self.pub.switch(False,self.pub.epoch)
        self.enable()
        self.now+=AUTO_INTERVAL+1
        self.pub.cycle()
        # Old apply was cancelled. A fresh master-on event refreshes the bound lot once.
        self.assertEqual(self.sink.sent,["28","28"])
        self.assertFalse(self.lab.records()["rows"][0]["config"]["apply"])
        self.pub.cycle()
        self.now+=AUTO_INTERVAL
        apply()
        self.event(None,"CLOSED")
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28","28","0"])

    def test_admin_all_screens_ignores_previous_revocation(self):
        self.bind()
        with closing(self.lab.connect()) as db,db:
            db.execute("""UPDATE profiles SET data=json_set(data,'$.grant',json('false'),'$.grantLife','old')""")
        self.pub=Publisher(self.lab,self.sink)
        self.assertNotIn("grant",self.lab.state()["targets"][self.k]["profile"])
        self.pub.cycle()
        self.assertFalse(self.sink.sent)
        self.enable()
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])

    def test_new_screen_while_live_starts_off(self):
        self.enable()
        k="900002"
        with closing(sqlite3.connect(self.c.path)) as db,db:
            db.execute("INSERT INTO screens VALUES(?,'','','',1,0)",(k,))
            db.execute("INSERT INTO bindings VALUES(?,'A01')",(k,))
        with closing(sqlite3.connect(self.c.publish_status)) as db,db:
            db.execute("UPDATE trusted SET states=?",(json.dumps({k:1,self.k:1}),))
        target=self.lab.state()["targets"][k]
        self.assertFalse(target["sendEnabled"])
        self.pub.cycle()
        self.assertFalse(self.sink.sent)
        self.lab.switch_devices(DeviceSwitch(enabled=True,targets=[Ref(screen=k,binding=target["binding"],revision=0)]))
        self.pub.cycle()
        self.assertEqual(self.sink.sent,["28"])


    def test_collapsed_waiting(self):
        self.bind()
        self.enable()
        self.sink.answer="waiting"
        self.pub.cycle()
        for _ in range(3):
            self.pub.next_poll.clear()
            self.pub.cycle()
        with closing(self.lab.connect()) as db:
            self.assertEqual(db.execute("select count(*) from delivery_log where action='waiting'").fetchone()[0],1)

    def test_web_and_worker(self):
        app=FastAPI()
        with patch.object(lot_registry,"audit_screen"),patch.object(screen_registry,"audit_screen"):
            active=mount(app,self.c,[],self.lab.path,self.c.publish_status,self.sink)
            active.publisher.clock=lambda:self.now
            with TestClient(app) as client:
                client.cookies.set("parkbeam_local_session","test-only")
                def state():
                    return client.get(PREFIX+"/state").json()
                def post(url,**body):
                    reply=client.post(PREFIX+"/"+url,json=body)
                    self.assertEqual(reply.status_code,200,reply.text)
                    return reply.json()
                def wait_for(predicate):
                    deadline=time.monotonic()+5
                    while not predicate():
                        self.assertLess(time.monotonic(),deadline)
                        time.sleep(.03)
                self.assertFalse(state()["live"])
                post("switch",enabled=True,epoch=state()["epoch"])
                post("lock/reserve",**self.ref())
                ticket=post("prepare",**self.ref(),style={},digits="15")["ticket"]
                self.assertEqual(post("send",screen=self.k,ticket=ticket)["result"],"waiting")
                wait_for(lambda:not self.lab.busy(self.k) or not state()["targets"][self.k]["profile"]["pending"])
                post("lock/release",**self.ref())
                self.bind()
                wait_for(lambda:self.sink.sent==["15","28"])
                self.event(None,"CLOSED")
                self.now+=AUTO_INTERVAL
                wait_for(lambda:self.sink.sent==["15","28","0"])
                post("switch",enabled=False,epoch=state()["epoch"])
                self.assertFalse(state()["live"])

    def test_stale_and_denied(self):
        self.bind()
        self.enable()
        self.device(False)
        self.pub.cycle()
        self.device(True)
        with closing(sqlite3.connect(self.c.events)) as db,db:
            db.execute("UPDATE metadata SET value='inactive' WHERE name='service'")
        self.pub.cycle()
        self.assertFalse(self.sink.sent)
        self.event(6)
        with closing(sqlite3.connect(self.c.publish_status)) as db,db:
            db.execute("UPDATE sync SET failed=success")
        self.pub.cycle()
        self.assertFalse(self.sink.sent)


