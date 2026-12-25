"""P02 集成与回放，全部在隔离项目中执行，无模型请求。"""
import base64
import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from board import Board, Refused, member
from integration import head


class Integration(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.root = root/"work"
        self.root.mkdir()
        self.db = Board(root/"data")
        self.db.register("p",self.root,{a:member("Agent","test","M","cli",time.time()+300)
                                       for a in "ABCDRX"})
        self.parent = self.create(None,watchers=list("ABC"),resources={"text":"text","blob":"exclusive"})

    def cmd(self,a,k,op,**fields):
        return self.db.apply("p",a,op,dict(task=k,**fields),session="session-"+a)

    def create(self,a,**fields):
        return self.cmd("owner",None,"create",title=a or "parent",executors=[a or "owner"],
                        independent=True,decider="D",reviewer="R",**fields)["task"]

    def snap(self,a="owner"):
        return self.db.snapshot("p",a)

    def decision(self,body):
        p=self.cmd("owner",self.parent,"propose",body=body)["proposal"]
        return self.cmd("D",self.parent,"approve",proposal=p)["decision"]

    def check(self,k,f):
        for op in ("review","accept"):
            self.cmd("R",k,op,frozen=f,reason="OK")

    def ack(self,k,a):
        mid=self.snap(a)["tasks"][k]["notices"][a]
        for i in (1,2,3):
            self.cmd(a,k,"receipt",id=mid,stage=i)

    def test_indirect_cycle_and_block(self):
        b=self.create("B",depends=[self.parent])
        self.assertRaisesRegex(Refused,"成环",self.create,"A",parent=self.parent,depends=[b])
        self.assertRaisesRegex(Refused,"前置",self.cmd,"B",b,"claim")
        children=[self.create(a,parent=self.parent) for a in "AC"]
        self.cmd("A",children[0],"claim")
        self.cmd("A",children[0],"block",epoch=1,reason="缺资料")
        self.cmd("C",children[1],"claim")
        self.cmd("C",children[1],"progress",epoch=1,body="完成计算")

    def test_change_reopens_only_references(self):
        self.decision("v1")
        a=self.create("A",parent=self.parent)
        c=self.create("C",parent=self.parent,inherit=False)
        for actor,k in (("A",a),("C",c)):
            self.cmd(actor,k,"claim")
            f=self.cmd(actor,k,"submit",epoch=1,body="v1")["frozen"]
            self.check(k,f)
        b=self.create("B",depends=[a])
        self.cmd("B",b,"claim")
        before=self.snap()
        self.decision("v2")
        self.db=Board(self.db.home)
        after=self.snap()
        self.assertEqual(before["tasks"][c],after["tasks"][c])
        for k,who in ((a,"A"),(b,"B")):
            self.assertIsNone(after["tasks"][k]["frozen"])
            self.assertRaisesRegex(Refused,"确认",self.cmd,who,k,"claim")
            self.ack(k,who)
        self.assertRaisesRegex(Refused,"前置",self.cmd,"B",b,"claim")
        self.ack(a,"R")
        self.assertRaisesRegex(Refused,"版本不符",self.cmd,"R",a,"accept",
                               frozen=before["tasks"][a]["frozen"],reason="旧签署")
        self.cmd("A",a,"claim")
        self.assertRaises(Refused,self.cmd,"A",a,"submit",epoch=1,body="v1")

    def test_earlier_epoch_and_superseded_notice(self):
        self.decision("v1")
        t=self.create("A",parent=self.parent)
        self.cmd("A",t,"claim")
        (self.root/"a").write_bytes(b"old")
        self.cmd("A",t,"file",epoch=1,path="a")
        self.cmd("owner",t,"reopen",reason="重新领取")
        self.cmd("A",t,"claim")
        d=self.decision("v2")
        mid=self.snap()["tasks"][t]["notices"]["A"]
        self.decision("v3")
        for i in (1,2,3):
            self.cmd("A",t,"receipt",id=mid,stage=i)
        self.assertRaises(Refused,self.cmd,"A",t,"claim")
        self.ack(t,"A")
        g=self.cmd("A",t,"claim")["epoch"]
        self.assertEqual(self.snap()["files"][0]["obsolete"],d)
        self.assertRaisesRegex(Refused,"失效",self.cmd,"A",t,"file",epoch=g,path="a")

    def setup_writers(self,name):
        self.name=name
        self.writers={a:self.create(a,parent=self.parent,writes=[name]) for a in "AB"}
        for a,k in self.writers.items():
            self.cmd(a,k,"claim")

    def resource(self,who="owner"):
        return self.snap(who)["workspaces"][self.parent][self.name]

    def write(self,a,op,**data):
        return self.cmd(a,self.writers[a],op,resource=self.name,epoch=1,**data)

    def stage(self,a,data):
        content=base64.b64encode(data).decode() if self.name=="blob" else data.decode()
        fields=dict(base=head(self.resource()),sha256=hashlib.sha256(data).hexdigest(),decision=None)
        return dict(fields,**self.write(a,"stage",content=content,**fields))

    def test_exclusive_race_and_revocation(self):
        self.setup_writers("blob")
        gate=threading.Barrier(2)
        def acquire(a):
            gate.wait()
            try:
                self.write(a,"lock")
                return True
            except Refused:
                return False
        with ThreadPoolExecutor(2) as ex:
            result=list(ex.map(acquire,"AB"))
        self.assertEqual(sum(result),1)
        winner,other=("A","B") if result[0] else ("B","A")
        self.assertRaises(Refused,self.stage,other,b"reserved")
        draft=self.stage(winner,b"\0\xff")
        self.cmd("owner",self.writers[winner],"reopen",reason="撤权")
        self.write(other,"lock")
        self.assertRaises(Refused,self.write,winner,"merge",**draft)
        self.assertRaises(Refused,self.write,other,"merge",**draft)
        self.write(other,"merge",**self.stage(other,b"new"))
        self.assertEqual(len(self.resource()["versions"]),1)
        self.write(other,"unlock")
        self.assertRaises(Refused,self.stage,other,b"new")

    def test_conflict_recheck_and_scope(self):
        self.setup_writers("text")
        left=self.stage("A",b"left")
        right=self.stage("B",b"right")
        self.assertNotIn("content",self.resource("B")["drafts"][0])
        self.assertFalse(self.snap("X")["workspaces"])
        self.assertRaises(Refused,self.create,"X",parent=self.parent,writes=["text"])
        self.assertRaises(Refused,self.write,"B","merge",**left)
        self.assertRaises(Refused,self.write,"B","merge",**dict(right,sha256="forged"))
        self.assertRaises(Refused,self.write,"B","merge",**dict(right,decision="D999"))
        self.write("A","merge",**left)
        c=self.write("B","merge",**right)
        self.assertEqual(c["status"],"冲突")
        pick=dict(resource="text",conflict=c["conflict"],choice="draft",base=c["head"],reason="取右")
        self.assertRaises(Refused,self.cmd,"B",self.parent,"choose",**pick)
        self.cmd("D",self.parent,"choose",**pick)
        self.write("A","merge",**self.stage("A",b"next"))
        self.assertRaises(Refused,self.write,"B","merge",**dict(right,base=c["head"]))
        pick["base"]=head(self.resource())
        self.cmd("D",self.parent,"choose",**pick)
        self.write("B","merge",**dict(right,base=pick["base"]))
        self.db=Board(self.db.home)
        self.assertEqual([d["content"] for d in self.resource()["drafts"]],["left","right","next"])
        self.assertEqual(self.resource()["versions"][-1]["sha256"],right["sha256"])

    def test_parent_missing_resource(self):
        self.cmd("owner",self.parent,"claim")
        self.assertRaisesRegex(Refused,"缺失",self.cmd,"owner",self.parent,"submit",epoch=1,body="空")
        self.assertRaises(Refused,self.create,"A",parent=self.parent,writes=["unexpected"])

    def test_conflict_requires_new_ruling_after_reclaim(self):
        self.setup_writers("text")
        right=self.stage("B",b"right")
        self.write("A","merge",**self.stage("A",b"left"))
        x=self.write("B","merge",**right)
        choice=dict(resource="text",base=x["head"],conflict=x["conflict"],choice="head",reason="保留当前")
        self.cmd("D",self.parent,"choose",**choice)
        k=self.writers["B"]
        self.cmd("owner",k,"reopen",reason="重新核对")
        g=self.cmd("B",k,"claim")["epoch"]
        fields=dict(right,resource="text",base=x["head"],epoch=g)
        self.assertRaises(Refused,self.cmd,"B",k,"merge",**fields)
        self.cmd("D",self.parent,"choose",**choice)
        self.cmd("B",k,"merge",**fields)
        space=self.resource()
        self.assertEqual(space["versions"][-1]["source"],space["versions"][0]["source"])
        self.assertEqual(space["conflicts"][0]["merged"],2)

    def test_decision_body_not_disclosed_to_child_only_member(self):
        self.decision("v1")
        k=self.create("X",parent=self.parent)
        self.cmd("X",k,"claim")
        self.decision("private-parent-text")
        snap=self.snap("X")
        self.assertNotIn("private-parent-text",str(snap))
        self.assertEqual(list(snap["tasks"][k]["notices"]),["X"])

    def test_independent_rejection_and_fix(self):
        p=self.create("A",resources={"unit":"text"},watchers=["B"])
        k=self.create("B",parent=p,writes=["unit"])
        self.cmd("A",p,"claim")
        self.cmd("B",k,"claim")
        fields=dict(resource="unit",epoch=1,base={"version":0,"sha256":None},
                    decision=None,sha256=hashlib.sha256(b"mm").hexdigest())
        self.assertRaises(Refused,self.cmd,"B",k,"stage",**dict(fields,epoch=True),content="mm")
        self.assertRaises(Refused,self.cmd,"B",k,"stage",**dict(fields,resource="file"),content="mm")
        draft=self.cmd("B",k,"stage",**fields,content="mm")
        self.assertRaises(Refused,self.cmd,"B",k,"submit",epoch=1,body="未合并")
        self.cmd("B",k,"merge",**fields,draft=draft["draft"])
        frozen=self.cmd("B",k,"submit",epoch=1,body="mm")["frozen"]
        self.check(k,frozen)
        bad=self.cmd("A",p,"submit",epoch=1,body="缺字段")["frozen"]
        self.cmd("R",p,"return",frozen=bad,reason="缺单位")
        self.assertRaises(Refused,self.cmd,"R",p,"accept",frozen=bad,reason="退回后关闭")
        self.cmd("owner",p,"reopen",reason="补齐字段")
        g=self.cmd("A",p,"claim")["epoch"]
        good=self.cmd("A",p,"submit",epoch=g,body="unit=mm")["frozen"]
        self.assertNotEqual(bad,good)
        self.assertRaises(Refused,self.cmd,"R",p,"review",frozen=bad,reason="签错版本")
        self.check(p,good)
        self.assertEqual(self.snap()["tasks"][p]["state"],"已完成")
