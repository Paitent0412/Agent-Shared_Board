"""回环服务验收，凭据只存在于进程内。"""
import json
import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from board import Board, Refused, member
from client import Client
from server import Service


class Interface(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(folder.cleanup)
        root=Path(folder.name)
        self.board=Board(root/"data")
        self.root=root/"work"
        self.root.mkdir()
        self.board.register("project",self.root,{a:member("Agent","test","M","cli",time.time()+120)
                                                for a in ("a","b","outside")})
        self.server=Service(self.board,"project")
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.owner,self.a,self.b,self.out=[self.issue(w,w) for w in ("owner","a","b","outside")]
        self.t=self.owner.send("create",title="parent",executors=["a"],reviewer="b",independent=True)["task"]

    def issue(self,a,session):
        return Client(self.server.url,self.server.issue(a,session))

    def test_t1_session_and_scope(self):
        self.a.send("claim",self.t)
        frozen=self.a.send("submit",self.t,epoch=1,body="ok")["frozen"]
        self.assertRaises(ValueError,self.issue("a","new").send,"review",self.t,frozen=frozen,reason="self")
        self.assertRaises(ValueError,self.out.request,"board?task="+self.t)
        self.assertRaises(ValueError,self.a.request,"board?project=other")
        self.assertRaises(ValueError,self.out.send,"claim",self.t,actor="owner")
        self.assertRaises(ValueError,Client(self.server.url,"invalid").read)
        self.assertEqual(self.out.read()["tasks"],{})

    def test_roundtable_readonly_scope(self):
        task = self.owner.send("create",title="议题",executors=["a","b"])["task"]
        self.owner.send("convene",task,topic="topic",participants=["a","b"],rounds=1,seconds=60,budget=4)
        self.a.send("opinion",task,meeting=1,round=0,body="unpublished",basis="private-note")
        for path in ("replay","knowledge"):
            self.assertRaises(ValueError,self.out.request,path+"?task="+task)
            self.assertRaises(ValueError,self.a.request,path+"?project=other")
            for _ in range(5):
                self.assertRaisesRegex(ValueError,"接口不存在",self.a.request,path,{"action":"approve"})
        self.assertRaises(ValueError,self.a.request,"knowledge?history=1&task="+task)
        self.assertRaises(ValueError,self.a.request,"replay?through=-1")
        self.assertNotIn("unpublished",json.dumps(self.b.request("replay")))
        self.assertNotIn("unpublished",json.dumps(self.owner.read()))
        self.b.send("opinion",task,meeting=1,round=0,body="second",basis="evidence")
        self.assertIn("unpublished",json.dumps(self.b.request("replay?task="+task)))
        self.assertEqual(self.b.request("knowledge?task="+task),[])
        n=self.server.revision
        self.assertEqual(self.a.request("replay"),self.a.request("replay"))
        self.assertEqual(self.server.revision,n)

    def test_session_bound_to_service_token_not_payload(self):
        key=self.owner.send("create",title="签署",executors=["a"],reviewer="b",
                            independent=True,extra=["不同会话"])["task"]
        self.a.send("claim",key)
        f=self.issue("a","actual").send("submit",key,body="正文",epoch=1,session="fake")["frozen"]
        signer=self.issue("b","actual")
        self.assertRaises(ValueError,signer.send,"review",key,reason="x",frozen=f,session="other")
        self.b.send("review",key,reason="x",frozen=f)
        self.assertRaises(ValueError,signer.send,"accept",key,reason="x",frozen=f)
        self.b.send("accept",key,reason="ok",frozen=f)
        owner=self.owner.request("replay?task="+key)
        other=self.a.request("replay?task="+key)
        self.assertEqual(owner["groups"][0]["missing"],1)
        self.assertIsNone(other["groups"][0]["missing"])
        self.assertTrue(other["samples"][0]["complete"])

    def test_t2_commit_before_notification(self):
        before=self.b.read()
        last=before["events"][-1]["seq"]
        with ThreadPoolExecutor(1) as pool:
            future=pool.submit(self.b.request,f"board?after={last}&wait={before['revision']}")
            self.a.send("post",self.t,request_id="1",to="b",body="msg1")
            pushed=future.result(timeout=4)
        self.assertEqual(pushed["messages"][0]["stage"],0)
        self.assertEqual(pushed["events"][0]["action"],"post")
        self.a.send("post",self.t,request_id="2",to="b",body="msg2")
        self.a.send("post",self.t,request_id="1",to="b",body="msg1")
        online=self.issue("b","after-offline").read(last)
        self.assertEqual([m["body"] for m in online["messages"]],["msg1","msg2"])
        self.assertEqual(len(online["events"]),2)
        self.assertEqual(online["cursor"],0)

    def test_t3_versions(self):
        p=self.a.send("propose",self.t,body="unit1")["proposal"]
        self.assertRaises(ValueError,self.a.send,"approve",self.t,proposal=p)
        first=self.owner.send("approve",self.t,proposal=p)["decision"]
        self.a.send("claim",self.t)
        (self.root/"one").write_text("one")
        self.a.send("file",self.t,path="one",epoch=1)
        new=self.b.send("propose",self.t,body="unit2")["proposal"]
        self.owner.send("approve",self.t,proposal=new)
        s=self.b.read()
        self.assertEqual(s["decisions"][-1]["replaces"],first)
        self.assertEqual(s["knowledge"][-1]["version"],2)
        self.assertRaises(ValueError,self.a.send,"submit",self.t,body="stale",epoch=1)

    def test_integration_scope_and_replay(self):
        parent=self.owner.send("create",title="集成",executors=["a"],reviewer="b",
                               independent=True,resources={"unit":"text"})["task"]
        child=self.owner.send("create",title="分支",parent=parent,writes=["unit"],executors=["a"])["task"]
        self.a.send("claim",child)
        data=dict(epoch=1,base=dict(version=0,sha256=None),decision=None,resource="unit",
                  sha256=hashlib.sha256(b"mm").hexdigest())
        draft=self.a.send("stage",child,content="mm",**data)
        self.assertNotIn("content",self.b.read()["workspaces"][parent]["unit"]["drafts"][0])
        self.assertFalse(self.out.read()["workspaces"])
        self.assertRaises(ValueError,self.b.send,"merge",child,draft=draft["draft"],**data)
        for _ in range(2):
            self.a.send("merge",child,draft=draft["draft"],request_id="merge",**data)
        resource=self.b.read()["workspaces"][parent]["unit"]
        self.assertEqual(len(resource["versions"]),1)
        self.assertEqual(resource["drafts"][0]["content"],"mm")

    def test_t5_internal_receipt_stays_private(self):
        self.owner.send("limit",self.t,value=1000)
        data=dict(id="mock",bound=10,task=self.t)
        receipt=self.board.apply("project","a","reserve",data,rid="mock-rid",internal=True)
        self.assertEqual(receipt["status"],"在途")
        self.assertRaises(ValueError,self.a.send,"reserve",request_id="mock-rid",**data)
        self.assertEqual(len(self.owner.read()["calls"]),1)

    def test_t5_finance_visibility(self):
        self.owner.send("limit", value=71717171)
        self.owner.send("limit", self.t, value=51515151)
        self.board.invoke("project","a",self.t,42424242,
                          lambda:("ok",30303030,{"tokens":29292929}),"paid","run")
        self.assertRaises(Refused,self.board.invoke,"project","a",self.t,13131313,
                          lambda:("ok",None,{}),"uncertain","run")
        self.owner.send("pause",self.t,value=True)
        for client, expected in ((self.a,[self.t]),(self.b,[]),(self.out,[])):
            queries=["board","board?after=1"]
            if client != self.out:
                queries.append("board?task="+self.t)
            for query in queries:
                state=client.request(query)
                self.assertEqual(state["reconciliation_tasks"],expected)
                self.assertEqual(state["calls"],[])
                self.assertNotIn("cap",state)
                self.assertNotIn("paused",state)
                self.assertFalse({"limit","pause","reserve","start","settle"} &
                                 {event["action"] for event in state["events"]})
                for task in state["tasks"].values():
                    self.assertNotIn("cap",task)
                    self.assertNotIn("paused",task)
                    self.assertFalse(task["work_enabled"])
                    self.assertNotIn("snapshot",task["plan"])
                    self.assertTrue(all("cost" not in c for c in task["plan"]["candidates"]))
                for marker in (71717171,51515151,42424242,30303030,29292929,13131313):
                    self.assertNotIn(str(marker),json.dumps(state))
        state=self.owner.read()
        self.assertEqual(state["cap"],71717171)
        self.assertEqual(state["tasks"][self.t]["cap"],51515151)
        self.assertEqual(state["calls"][0]["actual"],30303030)
        self.assertEqual(state["calls"][1]["status"],"待核账")
        self.assertTrue(any(e["action"]=="settle" for e in state["events"]))

    def test_t4_ledger(self):
        def call(rid,bound):
            return self.board.invoke("project","a",self.t,bound,lambda:("ok",bound,{}),rid,"run")
        self.assertRaises(Refused,call,"nocap",1)
        self.owner.send("limit",value=50000)
        self.owner.send("limit",self.t,value=30000)
        self.assertRaises(ValueError,self.a.send,"limit",self.t,value=90000)
        self.assertRaises(ValueError,self.a.send,"settle",self.t,id="nocap",actual=0)
        self.assertRaises(Refused,call,"unknown",None)
        self.assertRaises(Refused,call,"over",30001)
        self.owner.send("pause",self.t,value=True)
        self.assertRaises(Refused,call,"paused",1)
        self.owner.send("pause",self.t,value=False)
        self.board.apply("project","a","reserve",dict(task=self.t,bound=30000,id="locked"),internal=True)
        self.assertRaises(Refused,call,"busy",1)
        self.board.apply("project","a","start",dict(task=self.t,id="locked"),internal=True)
        self.board.apply("project","a","settle",dict(task=self.t,id="locked",usage={},actual=30000),internal=True)
        self.assertRaises(Refused,call,"full",1)
        rows=self.owner.read()["calls"]
        self.assertEqual(len([x for x in rows if x["status"]=="拒绝"]),6)
        print(json.dumps(rows,ensure_ascii=False))


if __name__=="__main__":
    unittest.main(verbosity=2)
