import unittest
from unittest.mock import patch
from core import process_guard as guard


class ProcessGuardTests(unittest.TestCase):
    identity=("owner",123,0)

    def probe(self,prev,t,ident=None,**kw):
        data=dict(http=200,ticks=t,listening=True,beat=str(t),limited=False)
        data.update(kw)
        return guard.evaluate(prev,ident or self.identity,data,t)

    def series(self,**kw):
        prev={}
        for t in range(180,331,30):
            prev,due=self.probe(prev,t,**kw)
        return prev,due

    def test_normal(self):
        self.assertEqual(self.series()[1],[])
        self.assertEqual(self.series(http=403,beat=None)[1],[])

    def test_hangs(self):
        for k,reason in [('ticks','main-stalled'),('beat','publisher-stalled'),
                         ('http','management-timeout'),('listening','no-listener')]:
            self.assertEqual(self.series(**{k:0})[1],[reason])

    def test_reset(self):
        prev={}
        for t in (160,190,220):
            prev,due=self.probe(prev,t,http=0)
            self.assertFalse(due)
        prev,due=self.probe(prev,250)
        self.assertFalse(prev["since"])
        self.assertFalse(self.probe(prev,280,http=0)[1])

    def test_grace_identity_and_gap(self):
        prev,_=self.series(http=0)
        self.assertFalse(self.probe(prev,360,("new",123,0),http=0)[1])
        self.assertFalse(self.probe(prev,360,("owner",124,0),http=0)[1])
        self.assertFalse(self.probe(prev,460,http=0)[1])
        self.assertFalse(self.probe({},60,http=0)[0]["since"])

    def test_vendor_and_safety(self):
        self.assertFalse(self.series(ticks=1,limited=True)[1])
        self.assertFalse(self.series(beat="protected")[1])
        self.assertFalse(self.series(beat=None)[1])

    def test_limit(self):
        prev,_=self.series(http=0)
        prev["actions"]=[300]
        self.assertFalse(self.probe(prev,360,http=0)[1])
        prev["actions"]=[80,200]
        prev["at"]=1400
        self.assertFalse(self.probe(prev,1430,http=0)[1])
        prev["at"]=4100
        self.assertTrue(self.probe(prev,4130,http=0)[1])

    def test_recovery(self):
        s,due=self.series(beat="frozen")
        s["due"]=due
        with patch.object(guard,"running",return_value=self.identity) as running, \
             patch.object(guard,"save") as write, patch.object(guard,"publisher",return_value="new") as pulse, \
             patch.object(guard.subprocess,"run") as run:
            f=lambda:guard.recover("admin-https",self.identity,{"admin-https":s})
            f()
            run.assert_not_called()
            pulse.return_value="frozen"
            running.return_value=None
            f()
            run.assert_not_called()
            running.return_value=self.identity
            f()
            write.assert_called_once()
            self.assertEqual(run.call_args.args[0][-2:],["try-restart","parkbeam-admin-https.service"])
            self.assertEqual(len(s["actions"]),1)

    def test_no_business_probe(self):
        for name in ("review","screen-status","ingress"):
            with self.assertRaises(ValueError):
                guard.web(name)
        with self.assertRaises(ValueError):
            guard.unit("ingress-test")

    def test_observe(self):
        with patch.object(__import__('sys'),'argv',['guard','--observe']), \
             patch.object(guard,'running',return_value=None),patch.object(guard,'save') as save, \
             patch.object(guard,'recover') as action:
            self.assertEqual(guard.main(),0)
            save.assert_not_called()
            action.assert_not_called()
