"""P07 离线接入合规与单槽往返。不启动真实进程或模型。"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from adapter import Endpoint
from board import Board, Refused, digest, member
from client import Client
from runtime import Runtime, Route, practice_routes, practice
from server import Service
from worker import Answer


class Exchange(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=Board(self.root/"data")
        (self.root/"project").mkdir()
        self.db.register("p", self.root/"project", {"other":member()})
        self.runtime=Runtime(self.db,"p")

    def command(self, action, **data):
        return self.runtime.configure(action,data,uuid.uuid4().hex,"boss")

    def bind(self, who, name, **fields):
        spec=self.runtime.specs[name]
        data=dict(actor=who,route=name,model="offline",seconds=3600,
                  scope=["input","thread"],revision=digest(spec))
        result=self.command("bind_agent", **dict(data,**fields))
        return self.command("check_agent",actor=who,epoch=result["epoch"])

    def pair(self):
        self.bind("A","demo-CLI")
        self.bind("B","demo-API")

    def begin(self, rid="start", **options):
        data=dict(a="A", b="B", epochs={"A":1,"B":1}, budget=0, rounds=3, seconds=600,
                  simulated=True,title="出库单",inputA="3 箱，另有 2 件散件",inputB="每箱 8 件，规则 v1")
        return self.runtime.begin(dict(data,**options),rid,"boss")["task"]

    def test_same_model_revoke_rotate_and_visibility(self):
        self.assertEqual(set(self.db.snapshot("p")["members"]),{"owner","other"})
        self.pair()
        self.assertRaises(Refused,self.bind,"A","demo-API",epoch=1)
        self.assertRaises(Refused,self.db.apply,"p","owner","host_issue",
                          dict(actor="A",epoch=1,session="steal"),internal=True)
        self.assertRaises(Refused,self.db.apply,"p","owner","configure",
                          dict(actors={"A":{}},adapters={},roles={},models={},groups={}),internal=True)
        self.command("disable_agent",actor="A",epoch=1)
        snapshot=Board(self.root/"data").snapshot("p")
        self.assertFalse(snapshot["members"]["A"]["binding"]["ready"])
        self.assertTrue(snapshot["members"]["B"]["binding"]["ready"])
        self.assertNotIn("binding",self.db.snapshot("p","other")["members"]["B"])
        self.assertRaises(Refused,self.begin)
        self.assertRaises(Refused,self.command,"bind_agent",actor="C",route="https://bad")
        self.assertRaises(Refused,self.bind,"sk-secret","demo-CLI")

    def test_http_owner_only_and_no_client_injection(self):
        with Service(self.db,"p") as service:
            threading.Thread(target=service.serve_forever,args=(.01,),daemon=True).start()
            try:
                owner=Client(service.url,service.issue("owner","boss"))
                other=Client(service.url,service.issue("other","reader"))
                route=owner.read()["routes"][0]
                self.assertNotIn("routes",other.read())
                data=dict(actor="A",route=route["name"],revision=route["revision"],model="offline",
                          scope=["input"],seconds=600,secret="forbidden",destination="forbidden")
                req=dict(action="bind_agent",data=data,rid="bind")
                self.assertRaises(ValueError,other.request,"runtime",req)
                self.assertRaises(ValueError,owner.send,"bind_agent",**data)
                owner.request("runtime",req)
                self.assertNotIn("forbidden",str(owner.read()))
                self.assertRaises(ValueError,other.request,"runtime",dict(action="continue",data={},rid="r"))
            finally:
                service.shutdown()

    def test_diagnostics_and_expiry(self):
        for code,word in [("path","路径"),("credential","凭据"),("destination","目的地"),
                          ("timeout","超时"),("exit","退出"),("silent","无回应")]:
            r=replace(practice_routes()["demo-API"],check=lambda:code)
            self.assertIn(word,r.diagnostic())
        self.pair()
        with patch("time.time",return_value=time.time()+901):
            self.assertRaisesRegex(Refused,"检查",self.begin)
        self.assertRaises(Refused,self.begin,a="B")
        self.bind("A","demo-CLI",epoch=1,scope=["input"])
        self.assertRaisesRegex(Refused,"授权",self.begin,epochs={"A":2,"B":1})

    def test_single_slot_roundtrip_replay_and_variation(self):
        self.pair()
        for i in (8,9):
            key="r"+str(i)
            task=self.begin(key,inputB=f"每箱 {i} 件，规则 v2")
            self.assertEqual(self.runtime.drive(task),"已交付，待审查")
            self.assertEqual(self.begin(key,inputB=f"每箱 {i} 件，规则 v2"),task)
            self.assertRaises(Refused,self.begin,key,inputB="不同内容")
            self.runtime.drive(task)
            state=self.db.snapshot("p",task=task)
            t=state["tasks"][task]
            self.assertIn(f"= {3*i+2} 件",t["submission"])
            self.assertTrue(t["frozen"])
            self.assertEqual(t["state"],"待审查")
            self.assertEqual([c["actor"] for c in state["calls"]],["A","B","A"])
            self.assertEqual([c["actual"] for c in state["calls"]],[0,0,0])
            ask,reply=state["messages"]
            self.assertEqual([ask["stage"],reply["stage"]],[3,3])
            self.assertTrue(ask["resolved"])
            self.assertEqual(reply["reply"],ask["id"])
            self.assertEqual({c["thread"] for c in state["calls"]},{ask["thread"]})
            self.assertNotIn("exchanges",self.db.snapshot("p","other"))
            self.assertNotIn("inputB",str(self.db.snapshot("p","A")))

    def test_pull_and_push_same_receipt(self):
        routes=practice_routes()
        routes["demo-API"]=Route(Endpoint("MCP","1","pull","L1",True),("offline",),"demo")
        self.runtime=rt=Runtime(self.db,"p",routes)
        self.pair()
        task=self.begin()
        self.assertIn("宿主",rt.drive(task))
        self.assertRaises(Refused,rt.take,task,"push","B")
        work=rt.take(task,"pull","B")
        self.assertNotIn("散件",str(work.inputs))
        self.assertRaises(Refused,rt.take,task,"pull","B")
        answer=practice(work)
        self.assertEqual(rt.complete(work,answer),rt.complete(work,answer))
        self.assertRaises(Refused,rt.complete,work,Answer("不同内容",0,{}))
        self.assertIn("已交付",rt.drive(task))
        state=self.db.snapshot("p")
        self.assertEqual([r["driver"] for r in state["calls"]],["push","pull","push"])
        self.assertEqual(len(state["messages"]),2)

    def test_paused_after_charge_replays_only_delivery(self):
        self.pair()
        task=self.begin()
        work=self.runtime.take(task,"push","A")
        self.db.apply("p","owner","pause",dict(task=task,value=True))
        self.runtime.complete(work,practice(work))
        self.assertRaisesRegex(Refused,"暂停",self.runtime.drive,task)
        self.assertEqual(len(self.db.snapshot("p")["calls"]),1)
        self.db.apply("p","owner","pause",dict(task=task,value=False))
        Runtime(self.db,"p").drive(task)
        self.assertEqual(len(self.db.snapshot("p")["calls"]),3)

    def test_competing_drivers_and_unknown_charge(self):
        self.pair()
        task=self.begin()
        def attempt(_):
            try:
                return self.runtime.take(task,"push","A")
            except Refused:
                return None
        with ThreadPoolExecutor(2) as pool:
            work,=[w for w in pool.map(attempt,range(2)) if w]
        self.runtime.complete(work,Answer("提问",None,{}))
        self.assertIn("待核账",Runtime(self.db,"p").drive(task))
        another=self.begin("another")
        self.assertRaises(Refused,self.runtime.drive,another)
        self.assertEqual(len(self.db.snapshot("p")["calls"]),1)

    def test_step_deadline_and_shared_capacity(self):
        self.pair()
        task=self.begin(rounds=1)
        self.assertIn("上限",self.runtime.drive(task))
        self.assertEqual(len(self.db.snapshot("p")["calls"]),1)
        other=self.begin("second",seconds=2)
        with patch("time.time",return_value=time.time()+4):
            self.assertRaisesRegex(Refused,"截止",self.runtime.drive,other)
        self.runtime.take(other,"push","A")
        self.assertRaisesRegex(Refused,"共享槽",self.runtime.drive,self.begin("third"))

    def test_unknown_result_no_retry_and_no_secret(self):
        def silent(work):
            raise TimeoutError("forbidden")
        routes=practice_routes()
        routes["demo-CLI"]=Route(Endpoint("CLI","1","push","L1",True,silent),("offline",),"demo")
        self.runtime=Runtime(self.db,"p",routes)
        self.pair()
        task=self.begin()
        for _ in range(2):
            self.assertIn("超时",self.runtime.drive(task))
        state=self.db.snapshot("p")
        self.assertEqual(len(state["calls"]),1)
        self.assertNotIn("forbidden",str(state))

    def test_paid_and_external_require_consent_and_budget(self):
        routes=practice_routes()
        for k,r in routes.items():
            routes[k]=replace(r,bound=2,endpoint=Endpoint(r.endpoint.kind,"1","push","L1",False,
                               lambda w:replace(practice(w),actual=2)),check=lambda:None)
        self.runtime=Runtime(self.db,"p",routes)
        self.assertRaisesRegex(Refused,"外发",self.bind,"A","demo-CLI")
        self.assertRaisesRegex(Refused,"付费",self.bind,"A","demo-CLI",external=True)
        self.bind("A","demo-CLI",external=True,paid=True)
        self.bind("B","demo-API",external=True,paid=True)
        self.assertRaises(Refused,self.begin)
        task=self.begin(simulated=False,budget=2)
        self.assertRaisesRegex(Refused,"限额",self.runtime.drive,task)
        self.assertEqual(len(self.db.snapshot("p")["calls"]),1)

    def test_transfer_invalidates_access_and_previous_proof(self):
        self.db.apply("p","owner","host_save",dict(actor="A",model="offline",adapter="CLI",
                      grant="scope",seconds=600))
        old=self.db.generation("p","A")
        self.assertRaises(Refused,self.bind,"A","demo-CLI",epoch=1)
        self.bind("A","demo-CLI",epoch=1,transfer=True)
        self.assertRaises(Refused,self.db.snapshot,"p","A",generation=old)
        self.assertRaises(Refused,self.db.generation,"p","A")
        self.bind("B","demo-API")
        task=self.begin(epochs={"A":2,"B":1})
        self.bind("B","demo-API",epoch=1)
        self.assertIn("授权已替换",self.runtime.resume(task))
        self.assertEqual(self.db.snapshot("p")["calls"],[])

    def test_decision_read_scope_and_pending_reconcile(self):
        self.pair()
        task=self.begin()
        self.db.apply("p","owner","propose",dict(task=task,body="只给获准身份"))
        self.db.apply("p","owner","approve",dict(task=task,proposal=1))
        self.assertIn("决定未获",self.runtime.resume(task))
        self.assertEqual(self.db.snapshot("p")["calls"],[])
        other=self.begin("other")
        work=self.runtime.take(other,"push","A")
        self.assertRaises(Refused,self.runtime.complete,replace(work,project="q"),practice(work))
        self.assertRaises(Refused,self.runtime.complete,replace(work,driver="pull"),practice(work))
        self.assertRaises(Refused,self.runtime.complete,replace(work,actor="B"),practice(work))
        self.assertRaises(Refused,self.runtime.complete,replace(work,adapter="demo-API"),practice(work))
        self.runtime.complete(work,replace(practice(work),actual=None))
        proof=dict(task=other,id=work.call,outcome="成功",evidence="离线核对",actual=0)
        for bad in (dict(proof,task=task),dict(proof,output="代填")):
            self.assertRaises(Refused,self.db.apply,"p","owner","reconcile",bad,internal=True)
        self.db.apply("p","owner","reconcile",dict(task=other,id=work.call,outcome="成功",
                      evidence="离线核对",actual=0),internal=True)
        self.assertIn("已交付",self.runtime.resume(other))
        self.assertEqual(len(self.db.snapshot("p")["calls"]),3)

    def test_changed_version_and_stale_diagnostics(self):
        self.pair()
        task=self.begin()
        routes=practice_routes()
        routes["demo-CLI"]=replace(routes["demo-CLI"],endpoint=Endpoint("CLI","2","push","L1",True,practice))
        self.runtime=Runtime(self.db,"p",routes)
        self.assertIn("重新绑定", self.runtime.resume(task))
        self.assertEqual(self.db.snapshot("p")["calls"],[])
        self.command("check_agent",actor="A",epoch=1)
        self.assertFalse(self.db.snapshot("p")["members"]["A"]["binding"]["ready"])

    def test_offline_format_and_zero_budget(self):
        self.pair()
        self.assertRaises(Refused,self.begin,inputB="无装箱规则")
        self.assertEqual(self.db.snapshot("p")["tasks"],{})
        self.db.apply("p","owner","limit",dict(value=0))
        task=self.begin()
        self.assertIn("限额",self.runtime.resume(task))
        self.assertIn("限额",self.db.snapshot("p")["exchanges"][task]["status"])
        self.assertEqual(self.db.snapshot("p")["calls"],[])

    def test_delete_only_by_owner_and_no_id_reuse(self):
        self.pair()
        task=self.begin()
        data=dict(actor="A",epoch=1)
        for who in ("A","other","owner"):
            self.assertRaises(Refused,self.db.apply,"p",who,"member_delete",data)
        self.runtime.drive(task)
        frozen=self.db.snapshot("p")["tasks"][task]["frozen"]
        for action in ("review","accept"):
            self.db.apply("p","owner",action,dict(task=task,frozen=frozen,reason="离线复核"))
        self.assertRaises(Refused,self.db.apply,"p","owner","member_delete",dict(actor="owner"))
        self.assertRaises(Refused,self.db.apply,"p","owner","member_delete",dict(data,epoch=0))
        self.db.apply("p","owner","member_delete",data)
        state=Board(self.root/"data").snapshot("p")
        self.assertTrue(state["members"]["A"]["deleted"])
        self.assertNotIn("binding",state["members"]["A"])
        self.assertEqual(state["tasks"][task]["frozen"],frozen)
        self.assertEqual(len(state["messages"]),2)
        self.assertRaises(Refused,self.db.snapshot,"p","A")
        self.assertRaises(Refused,self.bind,"A","demo-CLI")
        self.assertRaises(Refused,self.db.apply,"p","owner","create",dict(title="invalid",executors=["A"]))

    def test_reject_replace_and_human_accept_exact_version(self):
        self.pair()
        task=self.begin()
        self.runtime.drive(task)
        old=self.db.snapshot("p")["tasks"][task]
        key=dict(task=task,frozen=old["frozen"],reason="核对新规则")
        self.db.apply("p","owner","return",key)
        self.assertRaises(Refused,self.db.apply,"p","owner","reopen",key)
        self.begin("retry",retry=task,epoch=old["epoch"],frozen=old["frozen"],inputB="每箱 9 件 v2")
        self.runtime.drive(task)
        self.assertRaises(Refused,self.db.apply,"p","owner","review",key)
        t=self.db.snapshot("p")["tasks"][task]
        self.assertEqual(t["version"],2)
        self.assertEqual(t["history"][0]["frozen"],key["frozen"])
        self.assertIn("29 件",t["submission"])
        key["frozen"]=t["frozen"]
        self.db.apply("p","owner","review",key)
        self.assertEqual(self.db.snapshot("p")["tasks"][task]["state"],"待验收")
        self.assertRaises(Refused,self.db.apply,"p","A","accept",key)
        self.assertRaises(Refused,self.db.apply,"p","owner","accept",key,internal=True)
        packet=self.db.review_packet("p","owner",task)
        with self.assertRaisesRegex(Refused,"由人最终验收"):
            self.db.record_verdict(packet,"验收通过：模型拟签","bot")
        self.db.apply("p","owner","accept",key)
        t=Board(self.root/"data").snapshot("p")["tasks"][task]
        self.assertEqual([v["action"] for v in t["signatures"]],["return","review","accept"])
        self.assertEqual(t["state"],"已完成")

    def test_tampered_receipt_cannot_be_signed(self):
        from board import packed
        self.pair()
        task=self.begin()
        self.runtime.drive(task)
        with self.db.tx(True) as db:
            state,_=self.db.load(db,"p","owner")
            state["calls"][1]["session"]="altered"
            db.execute("UPDATE projects SET state=? WHERE pid='p'",(packed(state),))
        key=dict(task=task,frozen=state["tasks"][task]["frozen"],reason="check")
        self.assertRaises(Refused,self.db.apply,"p","owner","review",key)
