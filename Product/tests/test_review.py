"""签署与退回回归，按真实服务入口传入会话，全部离线。"""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from board import Board, Refused, member


class Review(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.db = Board(root/"data")
        self.project = root/"project"
        self.project.mkdir()
        members = {a:member("Agent","fixture","M","loop",time.time()+120) for a in "AR"}
        self.db.register("p", self.project, members, cap=30)
        self.task = self.create()

    def create(self, **extra):
        fields = dict(title="复核", executors=["A"], independent=True, reviewer="R", extra=["不同会话"])
        return self.db.apply("p","owner","create",dict(fields, **extra))["task"]

    def do(self, who, op, session="local", **data):
        return self.db.apply("p",who,op,dict(task=self.task,**data),session=session)

    def state(self):
        return self.db.snapshot("p")["tasks"][self.task]

    def submit(self, claim):
        self.do("A","claim",claim)
        return self.do("A","submit","S2",epoch=1,body="正文")["frozen"]

    def check_sessions(self, claim):
        f = self.submit(claim)
        denied = dict(reason="检查", frozen=f)
        self.assertRaises(Refused,self.do,"R","review","S2",**denied)
        self.assertEqual(self.state()["state"],"待审查")
        self.assertRaises(Refused,self.do,"R","review","local",**denied)
        self.do("R","review","R1",**denied)
        self.assertRaises(Refused,self.do,"R","accept","S2",**denied)
        self.do("R","accept","R2",**denied)
        for sig in self.state()["signatures"]:
            self.assertIn("S2",[p["session"] for p in sig["contributors"]])

    def test_default_claim_then_real_submit(self):
        self.check_sessions("local")

    def test_other_claim_then_real_submit(self):
        self.check_sessions("S1")

    def test_uuid_alias_and_return_with_reason(self):
        self.do("A","claim","a")
        self.do("A","submit","ABCD1234-5678-1234-ABCD-123456789012",epoch=1,body="正文")
        packet=self.db.review_packet("p","R",self.task)
        self.assertRaises(Refused,self.db.record_verdict,packet,"退回：需重算","abcd123456781234abcd123456789012")
        self.db.record_verdict(packet,"退回：需重算","R")
        self.assertEqual(self.state()["reason"],"退回：需重算")

    def test_verdict_after_settlement(self):
        self.submit("claim")
        packet=self.db.review_packet("p","R",self.task)
        session="real-reviewer"
        reply=self.db.invoke("p","R",self.task,1,lambda:("退回：补材料",1,{},session),"r1","host-request")
        self.db.record_verdict(packet,reply,session)
        self.assertEqual(self.state()["state"],"退回")
        self.assertEqual(self.db.snapshot("p")["calls"][0]["status"],"已结算")
        self.assertEqual(self.state()["signatures"][0]["session"],session)

    def test_real_writes_and_unidentified_submit(self):
        self.do("A","claim","S1")
        self.assertRaises(Refused,self.do,"A","submit",epoch=1,body="未标会话")
        self.assertEqual(self.state()["state"],"执行中")
        (self.project/"x").write_text("file")
        self.do("A","file","file-session",epoch=1,path="x")
        self.do("A","progress","progress-session",epoch=1,body="ready")
        f=self.do("A","submit","S2",epoch=1,body="正文")["frozen"]
        for session in ("S1","file-session","progress-session"," S2 "):
            self.assertRaises(Refused,self.do,"R","review",session,reason="x",frozen=f)

    def test_legacy_frozen_task_recovers_real_submit(self):
        import json
        f=self.submit("claim")
        with self.db.tx(True) as c:
            s,_=self.db.load(c,"p","owner")
            t=s["tasks"][self.task]
            t.pop("tracked_sessions")
            t["contributors"]=[dict(id="A",session="claim",model="M")]
            c.execute("UPDATE projects SET state=? WHERE pid='p'",(json.dumps(s),))
        self.assertRaises(Refused,self.do,"R","review","S2",reason="x",frozen=f)
        self.do("R","review","new",reason="ok",frozen=f)
        self.assertIn("S2",[p["session"] for p in self.state()["signatures"][0]["contributors"]])

    def test_reviewer_checks_children(self):
        parent=self.task
        self.task=self.create(parent=parent)
        f=self.submit("original")
        for action in ("review","accept"):
            self.do("R",action,"child-check",frozen=f,reason="ok")
        self.task=parent
        self.do("A","claim","a")
        top=self.do("A","submit","other",epoch=1,body="集成")["frozen"]
        self.assertRaises(Refused,self.do,"R","review","S2",reason="x",frozen=top)

    def test_trace_binding_stale_and_native_return(self):
        self.submit("S1")
        self.assertRaises(Refused,self.db.review_packet,"p","A",self.task)
        packet=self.db.review_packet("p","R",self.task)
        record=self.db.record_verdict
        self.assertRaises(Refused,record,dict(packet,submission="伪造"),"审查通过：ok","x")
        self.assertRaises(Refused,record,packet,"审查通过：ok","S2")
        self.assertRaises(Refused,record,packet,"也许审查通过","x")
        self.do("owner","post",to="R",body="新信息")
        self.assertRaises(Refused,record,packet,"审查通过：ok","x")
        current=self.db.review_packet("p","R",self.task)
        self.assertEqual(record(current,"审查通过：与原文一致","first")["state"],"待验收")
        final=self.db.review_packet("p","R",self.task)
        verdict=record(final,"退回","second","r2")
        self.assertEqual(verdict["state"],"退回")
        self.assertEqual(record(final,"退回","second","r2"),verdict)
        self.assertRaises(Refused,record,final,"退回","different","r2")
        sig=self.state()["signatures"][-1]
        self.assertEqual((sig["action"],sig["trace"],sig["session"]),("return",final["trace"],"second"))
        self.assertIn("未提供理由",sig["reason"])
        called=[]
        self.assertRaises(Refused,self.db.invoke,"p","A",self.task,1,lambda:called.append("x"),"id","s")
        self.assertFalse(called)

    def test_dispatched_execution_session_and_reconciliation(self):
        self.do("A","claim","start")
        self.assertRaises(Refused,self.db.invoke,"p","A",self.task,1,lambda:("value",0,{}),"id","req")
        self.assertEqual(self.db.snapshot("p")["calls"][0]["pending_output"],"value")
        proof=dict(id="id",actual=0,outcome="成功",evidence="fixture")
        self.assertRaises(Refused,self.db.apply,"p","owner","reconcile",dict(task=self.task,**proof),internal=True)
        self.db.apply("p","owner","reconcile",dict(task=self.task,execution_session="model-1",**proof),internal=True)
        self.db.invoke("p","A",self.task,1,lambda:("value2",0,{},"model-2"),"id2","req")
        f=self.do("A","submit","final",body="done",epoch=1)["frozen"]
        for session in ("model-1","model-2"):
            self.assertRaises(Refused,self.do,"R","review",session,reason="x",frozen=f)
        for op in ("审查通过","验收通过"):
            packet=self.db.review_packet("p","R",self.task)
            self.db.record_verdict(packet,op+"：核对一致","R")
        self.assertEqual(self.state()["state"],"已完成")

    def test_two_denominators_and_finance(self):
        f=self.submit("start")
        self.do("R","return","r",reason="修订",frozen=f)
        through=self.db.inspect("p","owner")["events"][-1]["seq"]
        self.do("owner","reopen",reason="重做")
        epoch=self.do("A","claim","a")["epoch"]
        self.db.invoke("p","A",self.task,1,lambda:("x",1,{},"model"),"c1","request")
        f=self.do("A","submit","S2",body="done",epoch=epoch)["frozen"]
        packet=self.db.review_packet("p","R",self.task)
        self.assertEqual([e["submission"] for e in packet["events"] if e["action"]=="submit"],["正文","done"])
        self.assertNotIn("submission",self.db.inspect("p","A")["events"][-1])
        for op in ("review","accept"):
            self.do("R",op,"r",reason="ok",frozen=f)
        first=self.db.inspect("p","owner",through=through)["groups"][0]
        self.assertEqual((first["rate"], first["attempts"]["rate"],first["pending"]),(None,0,1))
        self.task=self.create()
        self.do("A","claim","a")
        self.db.invoke("p","A",self.task,1,lambda:("x",1,{},"model"),"c2","request")
        self.do("owner","cancel",reason="计划改变")
        self.task=self.create()
        self.do("A","claim","a")
        self.do("A","block","a",epoch=1,reason="等授权")
        self.task=self.create()
        self.do("A","claim","a")
        result=self.db.inspect("p","owner")
        group,=result["groups"]
        self.assertEqual((group["total"],group["rate"],group["cancelled"],group["blocked"],
                          group["pending"],group["missing"]),(2,.5,1,1,1,0))
        self.assertEqual((group["attempts"]["total"],group["attempts"]["rate"]),(2,.5))
        self.assertEqual([s["complete"] for s in result["samples"]],[True,False,False,False])
        self.assertTrue(all(s["history_complete"] for s in result["samples"]))
        other,=self.db.inspect("p","A")["groups"]
        self.assertIsNone(other["missing"])
        self.assertIsNone(other["actual"])

    def test_confirmed_execution_failure_counts_without_terminal_state(self):
        self.do("A","claim","a")
        self.assertRaises(Refused,self.db.invoke,"p","A",self.task,2,lambda:("x",None,{},"m"),"err","s")
        data=dict(task=self.task,id="err",actual=0,outcome="失败",evidence="核对失败")
        self.db.apply("p","owner","reconcile",data,internal=True)
        for actor in ("owner","R"):
            group,=self.db.inspect("p",actor)["groups"]
            self.assertEqual((group["pending"],group["total"]),(1,0))
            a=group["attempts"]
            self.assertEqual((a["execution_failed"],a["rate"],a["total"]),(1,0,1))
