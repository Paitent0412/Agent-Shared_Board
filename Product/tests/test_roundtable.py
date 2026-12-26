"""X01 / X05 / X06，所有模型和时间均为离线夹具。"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from board import Board, Refused, member


class Collaboration(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)/"project"
        self.root.mkdir()
        self.db = Board(self.root.parent/"data")
        self.members = {w: member("Agent","sample","M","loop",time.time()+600) for w in "ABDRX"}
        self.db.register("p",self.root,self.members,cap=1000)
        self.create()

    def create(self, **fields):
        self.t = self.db.apply("p","owner","create",dict(title="sample", type="calc", difficulty="1",
            conditions="offline", executors=["A","B"], decider="D", reviewer="R",
            independent=True, **fields))["task"]

    def do(self, op, who="owner", **data):
        return self.db.apply("p",who,op,dict(task=self.t,**data),session="s"+who)

    def meet(self, budget=6, participants="AB", rounds=2):
        return self.do("convene",topic="sample",participants=list(participants),
                       rounds=rounds,budget=budget,seconds=10)["meeting"]

    def speak(self, who, n=0, m=1):
        return self.do("challenge" if n else "opinion",who,meeting=m,round=n,
                       body="private-"+who,basis="basis-"+who)

    def minutes(self, who="D", owner="A"):
        return self.do("minutes",who,meeting=1,consensus="c",dispute="d",basis="why",
                       pending=[dict(body="later",owner=owner)])

    def decide(self, text):
        p = self.do("propose","A",body=text)
        return self.do("approve","D",**p)

    def read(self, who="A", **args):
        return self.db.inspect("p",who,self.t,query="",**args)

    def test_blind_all_surfaces_and_single_adoption(self):
        self.assertRaises(Refused,self.meet,participants="AX")
        self.assertRaises(Refused,self.meet,participants="AR")
        self.meet()
        self.speak("A")
        self.assertRaises(Refused,self.speak,"A")
        self.assertRaises(Refused,self.speak,"B",1)
        for actor in ["owner","B","R","D"]:
            for view in [self.db.snapshot("p",actor),self.db.inspect("p",actor)]:
                self.assertNotIn("private-A",json.dumps(view))
                self.assertNotIn("basis-A",json.dumps(view))
        self.speak("B")
        self.assertRaises(Refused,self.minutes)
        for n in [1,2]:
            self.speak("B",n)
            self.speak("A",n)
        self.assertRaises(Refused,self.speak,"A",3)
        self.assertRaises(Refused,self.minutes,"A")
        self.assertRaises(Refused,self.minutes,"D","X")
        self.minutes()
        self.assertRaises(Refused,self.minutes)
        self.assertFalse(self.read())
        self.do("approve","D",proposal=2)
        self.assertRaises(Refused,self.do,"approve","D",proposal=1)
        self.assertEqual([k["body"] for k in self.read()],["private-B"])
        self.assertNotIn("private-A",json.dumps(self.db.inspect("p","R",through=3)))
        self.assertIn("basis-A",json.dumps(self.db.inspect("p","R")))

    def test_timeout_restart_and_partial_budget(self):
        self.meet()
        self.speak("A")
        with patch("time.time",return_value=time.time()+12):
            other = Board(self.root.parent/"data")
            t = other.snapshot("p","B")["tasks"][self.t]
            self.assertEqual(t["meetings"][0]["stop"],"超时")
            self.assertFalse(t["meetings"][0]["entries"])
            self.assertRaises(Refused,self.speak,"B")
            self.assertRaises(Refused,self.minutes)
        self.create()
        self.meet(budget=3)
        self.speak("A")
        self.speak("B")
        self.assertEqual(self.speak("B",1)["stop"],"预算用尽")
        self.assertRaises(Refused,self.speak,"A",1)
        self.minutes()

    def test_pause_and_changed_basis(self):
        self.meet()
        self.do("pause",value=True)
        self.assertRaises(Refused,self.speak,"A")
        self.do("pause",value=False)
        self.speak("A")
        self.decide("changed")
        self.assertRaises(Refused,self.speak,"B")
        self.assertNotIn("private-A",json.dumps(self.db.snapshot("p","D")))

    def test_effective_index_history_and_scope(self):
        self.decide("old")
        self.decide("new text")
        self.assertEqual(len(self.read()),1)
        self.assertRaises(Refused,self.read,history=True)
        self.assertRaises(Refused,self.do,"correct","D",id=2,body="fake",reason="r")
        self.do("correct","D",id=2,body="new",reason="r")
        self.assertFalse(self.db.inspect("p","A",query="text"))
        self.assertRaises(Refused,self.do,"withdraw","A",id=3,reason="r")
        self.do("withdraw","D",id=3,reason="r")
        self.assertFalse(Board(self.root.parent/"data").snapshot("p","B")["knowledge"])
        self.assertFalse(self.db.inspect("p","owner",query="new"))
        self.assertEqual([i["status"] for i in self.read("R",history=True)],["已替换","已纠错","已撤回"])
        self.assertRaises(Refused,self.read,"X")
        other = self.root.parent/"other"
        other.mkdir()
        self.db.register("q",other,self.members)
        self.assertFalse(self.db.inspect("q","D",query="new"))
        self.assertFalse(self.db.inspect("q","D")["events"])
        self.decide("third")
        self.do("expire_memory","D",id=4,expires=int(time.time())+5,reason="r")
        with patch("time.time",return_value=time.time()+8):
            self.assertFalse(self.read())

    def finish(self, epoch):
        f = self.do("submit","A",epoch=epoch,body="done")["frozen"]
        for action in ("review","accept"):
            self.do(action,"R",frozen=f,reason="ok")

    def test_accepted_source_and_integrity(self):
        self.do("claim","A")
        path = self.root/"file.txt"
        path.write_text("good")
        self.do("file","A",epoch=1,path=path.name)
        self.assertFalse(self.read())
        self.finish(1)
        self.assertEqual(self.read()[0]["kind"],"成果")
        path.write_text("changed")
        self.assertFalse(self.read())
        self.assertEqual(self.read("R",history=True)[0]["status"],"来源不符")

    def test_replay_hand_calculation_no_side_effects(self):
        self.do("claim","A")
        counter = []
        def provider():
            counter.append(1)
            return "ok",30,{}
        self.db.invoke("p","A",self.t,40,provider,"a","sA")
        frozen = self.do("submit","A",epoch=1,body="draft")["frozen"]
        self.do("return","R",reason="fix",frozen=frozen)
        self.do("reopen",reason="again")
        self.do("claim","A")
        self.finish(3)
        self.create()
        self.do("claim","A")
        self.db.invoke("p","A",self.t,40,provider,"b","sA")
        self.do("cancel",reason="discard")
        def dump():
            with self.db.tx() as c:
                return list(c.iterdump())
        before = dump()
        with patch.object(Board,"apply",side_effect=AssertionError),patch.object(Board,"invoke",side_effect=AssertionError):
            replay = self.db.inspect("p","owner")
            self.assertEqual(replay,self.db.inspect("p","owner"))
        self.assertEqual(before,dump())
        self.assertEqual(counter,[1,1])
        g, = replay["groups"]
        self.assertEqual([g[k] for k in ("passed","cancelled","total","rate","actual","unit","returns")],
                         [1,1,2,.5,60,60,1])
        self.assertEqual([e["reason"] for e in replay["events"] if e["action"]=="return"],["fix"])
        self.assertIsNone(self.db.inspect("p","A")["samples"][0]["actual"])
        self.assertNotIn("ledger",json.dumps(self.db.inspect("p","B")))

    def test_missing_cost_and_no_success(self):
        self.do("claim","A")
        self.assertRaises(Refused,self.db.invoke,"p","A",self.t,100,lambda:("?",None,{}),"x","sA")
        self.do("cancel",reason="stop")
        g, = self.db.inspect("p","owner")["groups"]
        self.assertEqual((g["cancelled"],g["missing"],g["actual"],g["unit"]),(1,1,None,None))
        self.create()
        self.do("claim","A")
        self.finish(1)
        g, = self.db.inspect("p","owner")["groups"]
        self.assertEqual((g["rate"],g["unit"]),(.5,None))
        self.create()
        self.do("cancel",reason="stop")
        self.assertIsNone(self.db.inspect("p","owner",self.t)["groups"][0]["unit"])

    def test_wait_clock_and_cutoff(self):
        start = int(time.time())
        with patch("time.time",return_value=start):
            self.create(slots=2)
        with patch("time.time",return_value=start+5):
            self.do("claim","A")
        with patch("time.time",return_value=start+11):
            self.finish(1)
        replay = self.db.inspect("p","owner",self.t)
        sample, = replay["samples"]
        self.assertEqual((sample["wait"],sample["seconds"],sample["manual"]),(5,11,1))
        self.assertIsNone(replay["groups"][0]["unit"])
        prefix = self.db.inspect("p","owner",through=replay["events"][1]["seq"])
        self.assertEqual(prefix["samples"][-1]["state"],"执行中")
        self.assertEqual(len(prefix["groups"]),2)

    def test_accepted_child_invalidated_with_parent(self):
        parent = self.t
        self.decide("v1")
        self.create(parent=parent)
        self.do("claim","A")
        self.finish(1)
        self.assertEqual(self.read()[0]["body"],"done")
        child = self.t
        self.t = parent
        self.decide("v2")
        self.t = child
        self.assertFalse(self.read())
        self.assertEqual(self.read("D",history=True)[0]["status"],"已失效")
        event = self.db.inspect("p","owner",child)["events"][-1]
        self.assertEqual((event["action"],event["decision"]),("联动","D002"))

    def test_meeting_must_capture_minutes_before_next(self):
        self.meet(rounds=1)
        for n in [0,1]:
            for w in "AB":
                self.speak(w,n)
        self.assertRaises(Refused,self.meet)
        self.minutes()
        self.assertEqual(self.meet(),2)
        self.do("approve","D",proposal=1)
        self.assertRaises(Refused,self.speak,"B",0,2)
        self.assertEqual(self.meet(),3)
