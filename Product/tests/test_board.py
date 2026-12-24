import json
import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"src"))
from board import Board, Refused, member, artifact
from planner import evaluate


class Checks(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(work.cleanup)
        self.root=Path(work.name)/"project"
        self.root.mkdir()
        self.db=Board(self.root.parent/"data")
        self.ids={k:member("Agent","grant", "M","local",time.time()+300) for k in "ABCD"}
        self.db.register("p", self.root,self.ids)
        self.t=self.do("create",title="检查",executors=["A","B"],watchers=["C","D"],
                       decider="D",reviewer="C",independent=True)["task"]

    def do(self,op,actor="owner",rid=None,session="one",**d):
        if op!="create":
            d.setdefault("task",self.t)
        return self.db.apply("p",actor,op,d,rid,session)

    def snap(self,a="owner"):
        return self.db.snapshot("p",a)

    def test_t1_race_cancel_idempotent(self):
        barrier=threading.Barrier(2)
        def attempt(who):
            barrier.wait()
            try:
                return self.do("claim",who,rid="first")
            except Refused:
                return None
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(attempt,["A","B"]))
        self.assertEqual(sum(bool(x) for x in results),1)
        holder=self.snap()["tasks"][self.t]["holder"]
        self.assertEqual(self.do("claim",holder,rid="first")["epoch"],1)
        self.assertEqual(len(self.snap()["events"]),2)
        self.assertRaises(Refused,self.do,"progress",holder,rid="first",epoch=1,body="x")
        self.do("cancel",reason="停止")
        self.assertRaises(Refused,self.do,"submit",holder,epoch=1,body="迟到")

    def test_t1_parent_rework(self):
        self.do("claim","A")
        child=self.do("create",title="child",parent=self.t)["task"]
        dep=self.do("create",title="next",depends=[child])["task"]
        self.assertRaises(Refused,self.do,"claim",task=dep)
        self.assertRaises(Refused,self.do,"submit","A",epoch=1,body="过早")
        self.do("claim",task=child)
        self.do("block",task=child,reason="未到货",epoch=1)
        for i in range(2):
            self.do("reopen",task=child,reason="条件满足")
            g=self.do("claim",task=child)["epoch"]
            frozen=self.do("submit",task=child,body="提交",epoch=g)["frozen"]
            if not i:
                self.do("return",task=child,frozen=frozen,reason="复测")
        for op in ("review","accept"):
            self.do(op,task=child,frozen=frozen,reason="通过")
        self.assertIn("自检", self.snap()["tasks"][child]["signatures"][0]["basis"])
        self.do("claim",task=dep)
        self.do("submit","A",epoch=1,body="集成")

    def test_t1_identity(self):
        self.do("claim","A")
        f=self.do("submit","A",epoch=1,body="结果")["frozen"]
        self.assertRaises(Refused,self.do,"review","A",session="new",reason="自审",frozen=f)
        self.do("review","C",reason="独立",frozen=f)
        self.do("accept","C",reason="独立",frozen=f)
        self.assertEqual(self.snap()["tasks"][self.t]["state"],"已完成")

    def test_t2_offline(self):
        last=self.snap("B")["events"][-1]["seq"]
        for i in (1,2,1):
            self.do("post","A",rid=str(i),body=str(i),to="B",question=True)
        self.db=Board(self.db.home)
        self.assertEqual(len(self.db.snapshot("p","B",last)["events"]),2)
        self.assertEqual([m["stage"] for m in self.snap("B")["messages"]],[0,0])
        self.assertFalse(self.snap("C")["messages"])
        for i in (2,1):
            for j in (1,2,3):
                self.do("receipt","B",id=i,stage=j)
            self.assertEqual(self.snap("B")["cursor"],0 if i==2 else 2)
            self.do("resolve","B",id=i)
        self.assertEqual(self.do("post","B",body="答",to="A",reply=1)["thread"],1)
        self.assertRaises(Refused,self.do,"receipt","A",id=1,stage=1)

    def test_t2_cross_project(self):
        other=self.root.parent/"other"
        other.mkdir()
        self.db.register("other",other)
        self.assertRaises(Refused,self.db.snapshot,"other","A")
        self.assertRaises(Refused,self.db.apply,"other","A","post",dict(task=self.t,body="窥探"))
        self.assertFalse(self.db.snapshot("other")["files"])

    def test_t3_path_and_authority(self):
        self.do("claim","A")
        idx=self.do("propose","B",body="用米")["proposal"]
        self.assertRaises(Refused,self.do,"approve","A",proposal=idx)
        self.do("approve","D",proposal=idx)
        self.do("post","A",to="B",body="覆盖为英尺")
        f=self.root/"out.txt"
        f.write_text("metre")
        for p in ("../a",str(f),"missing","a:b","..\\out.txt"):
            self.assertRaises(Refused,self.do,"file","A",path=p,epoch=1)
        self.do("file","A",epoch=1,path="out.txt")
        state=self.snap()
        self.assertEqual(state["knowledge"][0]["body"],"用米")
        self.assertEqual(state["decisions"][0]["signer"]["id"],"D")
        self.assertEqual(state["files"][0]["decision"],state["tasks"][self.t]["current"])
        frozen=self.do("submit","A",epoch=1,body="文件")["frozen"]
        self.do("review","C",frozen=frozen,reason="审查")
        f.write_text("wrong")
        self.assertRaises(Refused,self.do,"accept","C",frozen=frozen,reason="验收")
        f.unlink()
        self.assertRaises(Refused,self.do,"accept","C",frozen=frozen,reason="验收")

    def test_t4_fees(self):
        hit=[]
        def call(i,bound=4,retry=None):
            return self.db.invoke("p","A",self.t,bound,lambda:(hit.append(i),4,{}),i,"s",retry_of=retry)
        self.assertRaises(Refused,call,"no-cap")
        self.do("limit",task=None,value=10)
        self.do("limit",value=6)
        self.assertRaises(Refused,call,"over",7)
        self.assertRaises(Refused,call,"unknown",None)
        self.do("pause",task=None,value=True)
        self.assertRaises(Refused,call,"paused",4,"over")
        self.do("pause",task=None,value=False)
        call("pass")
        self.assertRaises(Refused,call,"repeat",4,"pass")
        self.assertRaises(Refused,call,"pass")
        self.assertEqual(hit,["pass"])
        self.assertEqual(sum(c["status"]=="拒绝" for c in self.snap()["calls"]),5)

    def test_t4_serial(self):
        self.do("limit",task=None,value=7)
        started,release=threading.Event(),threading.Event()
        def provider():
            started.set()
            release.wait(3)
            return "ok",7,{}
        def send(i):
            return self.db.invoke("p","A",self.t,7,provider,i,"s")
        with ThreadPoolExecutor(2) as pool:
            future=pool.submit(send,"a")
            self.assertTrue(started.wait(2))
            self.assertRaises(Refused,send,"b")
            release.set()
            self.assertEqual(future.result(),"ok")
        self.assertRaises(Refused,send,"c")
        self.assertEqual(self.snap()["calls"][-2]["reason"],"在途或待核账，禁止并发")

    def test_t4_unsettled(self):
        self.do("limit",value=60)
        self.assertRaises(Refused,self.db.invoke,"p","A",self.t,1,lambda:(0,None,{}),"x","s")
        self.db=Board(self.db.home)
        self.assertRaises(Refused,self.db.invoke,"p","A",self.t,1,lambda:1,"y","s")

    def test_t4_limit_change_before_dispatch(self):
        self.do("limit",value=60)
        self.db.apply("p","A","reserve",dict(task=self.t,id="z",bound=50),internal=True)
        self.do("limit",value=40)
        row=self.db.apply("p","A","start",dict(task=self.t,id="z"),internal=True)
        self.assertEqual(row["status"],"拒绝")
        self.db.invoke("p","A",self.t,20,lambda:("ok",20,{}),"next","s")

    def test_t4_m07(self):
        # 可共享的独立合成输入，保证未携带本机受限档案的检出也能验证六种选择。
        def plan(times, expected, *, lock=False, **changes):
            def person(name):
                return dict(id=name,kind="人",ready=0,available=True,authorized=True)
            jobs=[dict(job=i,minutes=m,write="single" if lock else i,after=[])
                  for i,m in enumerate(times)]
            spec=dict(rule="M07-1.0",jobs=jobs,executors=["one","two"],slots=2,
                      shared={"limit":2},authorized=True,decision=person("approval"),
                      review=None,mandatory=False,linked=False,prepare=2,split=1,
                      communication=1,sync=2,integration=3,retest=1,deadline=300,
                      budget=200,review_minutes=3)
            spec.update(changes)
            got=evaluate(spec)
            self.assertEqual((got["mode"],got["minutes"]),expected)

        plan([12],("单人",18))
        plan([12],("执行加复核",21),mandatory=True,
             review=dict(id="audit",kind="人",ready=0,available=True,authorized=True))
        plan([25,15],("独立并行",33))
        plan([25,15],("协作并行",35),linked=True)
        plan([25,15],("等待",None),budget=10)
        plan([25,15],("单人",46),lock=True)

    @unittest.skipUnless((HERE/"正式六例.json").exists() or (HERE/"变体.json").exists(),
                         "本机 P00 受限样本未随仓库分发")
    def test_t4_m07_local_archive(self):
        load=lambda n:json.loads((HERE/n).read_text(encoding="utf8"))
        cases=load("正式六例.json")
        inputs={c["id"]:c["input"] for c in cases}
        for variant in load("变体.json"):
            cases.append(dict(variant,input={**inputs[variant["from"]],**variant["patch"]}))
        self.assertEqual(len(cases),20)
        for c in cases:
            result=evaluate(c["input"])
            self.assertEqual((result["mode"],result["minutes"]),tuple(c["expected"][k] for k in ("mode","minutes")),c["id"])

    def test_t4_override(self):
        jobs=[dict(job=i,write=i,minutes=30,after=[]) for i in ["a","b","c"]]
        task=self.do("create",title="test",jobs=jobs,executors=["A","B","C"],shared=3,slots=3)["task"]
        self.do("override",task=task,mode="单人",reason="校准")
        self.assertEqual(self.snap()["events"][-1]["detail"]["previous"],"独立并行")


if __name__=="__main__":
    unittest.main(verbosity=2)
