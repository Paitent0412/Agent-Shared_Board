"""回环服务验收，凭据只存在于进程内。"""
import json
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
