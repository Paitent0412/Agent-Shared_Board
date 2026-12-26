"""本地并发及故障注入。模型与费用均为测试夹具。"""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from board import Board, Refused, member
from client import Client
from server import Service
from worker import Runner, Answer, Background


def profiles():
    rights=dict(skills=["算术","校对"],data=["公开","专项"],tools=["读","转换"])
    cfg=dict(groups={"pool":{"slots":2,"cap":100}},roles={"计算":rights,"备用":rights},
             adapters={"local":dict(rights,kind="fixture",version="1",level="L2",group="pool")},
             models={},actors={})
    for who,model in zip("ABCR",["M1","M2","M1","M3"]):
        cfg["models"][model]=dict(rights,adapter="local",bound=10,estimate=4)
        cfg["actors"][who]=dict(role="计算",model=model,ready=0,
            grant=dict(rights,basis="测试",model=model,adapter="local"))
    return copy.deepcopy(cfg)


class Dispatch(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(work.cleanup)
        self.root=Path(work.name)
        self.db=Board(self.root/"data")
        self.cfg=profiles()
        self.pid="p"
        self.register()

    def register(self):
        path=self.root/self.pid
        path.mkdir()
        self.db.register(self.pid,path,{x:member("Agent","授权","M1","local",time.time()+600)
                                      for x in "ABCR"},cap=100)
        self.control("configure",**self.cfg)

    def control(self,op,**d):
        return self.db.apply(self.pid,"owner",op,d,internal=True)

    def snap(self,a="owner"):
        return self.db.snapshot(self.pid,a)

    def task(self,actors="ABC",**kw):
        values=dict(executors=list(actors),title="合成",reviewer="R",independent=True,
                    needs=dict(skills=["算术"],data=["专项"],tools=["读"]))
        return self.control("create",**dict(values,**kw))["task"]

    def enqueue(self,k,event):
        return self.control("enqueue",task=k,ticket=event)

    def allocate(self,k,event):
        self.enqueue(k,event)
        return self.control("allocate",task=k,ticket=event)

    def call(self,op,row,**kw):
        return self.control(op,task=row["task"],id=row["id"],**kw)

    def checkpoint(self,row,**kw):
        fields=dict(task=row["task"],progress="17",epoch=row["epoch"],failed=["曾超时"],next="乘4")
        return self.db.apply(self.pid,row["actor"],"checkpoint",dict(fields,**kw),session=row["session"])

    def switch(self,row):
        return self.control("handoff",task=row["task"],epoch=row["epoch"],reason="接力")

    def finish(self,row):
        self.call("dispatch",row)
        return self.call("finish",row,output="17",actual=3)

    def test_replacement_intersection_and_service_session(self):
        k=self.task()
        old=self.db.generation(self.pid,"A")
        self.cfg["actors"]["A"]["model"]="M2"
        self.assertRaises(Refused,self.control,"configure",**self.cfg)
        self.cfg["actors"]["A"]["grant"].update(model="M2",basis="新授权")
        self.cfg["models"]["M2"].update(data=["公开"],tools=["读"])
        self.control("configure",**self.cfg)
        self.assertRaises(Refused,self.db.snapshot,self.pid,"A",generation=old)
        self.assertNotIn(k,self.snap("A")["tasks"])
        self.assertRaises(Refused,self.db.apply,self.pid,"A","post",dict(task=k,to="owner",body="违规"))
        a=self.snap()["catalog"]["actors"]["A"]
        self.assertEqual((a["role"],a["rights"]["tools"],a["rights"]["data"]),("计算",["读"],["公开"]))
        self.assertNotIn("catalog",self.snap("C"))
        self.assertEqual(self.allocate(k,"e")["leader"],"C")
        self.assertEqual(self.snap()["queue"][0]["candidates"][-1]["reason"],"缺少授权或能力 data")

    def test_single_and_missing_reviewer(self):
        k=self.task()
        self.assertEqual(len(self.allocate(k,"one")["calls"]),1)
        self.assertRaises(Refused,self.db.apply,self.pid,"B","claim",dict(task=k))
        k=self.task("R")
        self.assertEqual(self.allocate(k,"none")["status"],"排队")
        self.assertNotIn("queue",self.snap("A"))

    def test_reviewer_expires_after_reservation(self):
        k=self.task("A")
        self.allocate(k,"ready")
        with self.db.tx(True) as c:
            s,_=self.db.load(c,self.pid,"owner")
            s["members"]["R"]["until"]=time.time()-1
            c.execute("UPDATE projects SET state=? WHERE pid=?",(json.dumps(s),self.pid))
        hits=[]
        runner=Runner(self.db,self.pid,{("local","M1"):lambda w:hits.append(w.call)})
        row,=runner.run_once()
        self.assertEqual((row["status"],row["reason"],hits),("拒绝","签署人不可用",[]))
        self.assertIsNone(self.snap()["tasks"][k]["holder"])

    def test_reviewer_switch_cannot_match_former_contributor(self):
        k=self.task("AB",extra=["不同型号"])
        self.allocate(k,"first")
        former,=self.snap()["calls"]
        self.finish(former)
        self.switch(former)
        self.cfg["actors"]["R"]["model"]="M1"
        self.cfg["actors"]["R"]["grant"].update(model="M1",basis="新复核型号")
        self.control("configure",**self.cfg)
        self.assertEqual(self.allocate(k,"next")["reason"],"复核型号与历史贡献冲突")
        self.assertEqual(len(self.snap()["calls"]),1)

    def test_shared_parallel_and_downgrade(self):
        jobs=[dict(job=x,write=x,minutes=50,after=[]) for x in "xyz"]
        k=self.task(slots=3,shared=3,jobs=jobs)
        plan=self.allocate(k,"e")
        self.assertEqual(len(plan["calls"]),2)
        self.assertEqual(self.snap()["queue"][0]["candidates"][-1]["reason"],"共享槽已满")
        k2=self.task("C",jobs=jobs,slots=3,shared=3)
        self.assertEqual(self.allocate(k2,"busy")["status"],"排队")
        gate=threading.Barrier(2)
        def answer(work):
            if work.task==k:
                gate.wait(timeout=4)
            return Answer(work.actor,5,{})
        runner=Runner(self.db,self.pid,{("local",m):answer for m in ("M1","M2")})
        rows=runner.run_once()
        self.assertEqual(len([x for x in rows if x["task"]==k]),2)
        self.assertEqual(len([x for x in rows if x["task"]==k2]),1)
        self.assertTrue(all(x["status"]=="已结算" for x in rows))

    def test_last_budget_and_duplicate_settlement(self):
        self.control("limit",value=10)
        # 独立人员、独立写区、两路共享槽，唯一争用项是最后 10 微元。
        keys=[self.task(a,jobs=[dict(job=a,write=a,minutes=10,after=[])]) for a in "AB"]
        for k in keys:self.enqueue(k,k)
        barrier=threading.Barrier(2)
        def attempt(k):
            barrier.wait()
            return self.control("allocate",task=k,ticket=k)["status"]
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(attempt,keys),["已分配","排队"])
        waiting=next(q for q in self.snap()["queue"] if q["status"]=="排队")
        self.assertIn("限额",waiting["reason"])
        row,=self.snap()["calls"]
        result=self.finish(row)
        self.assertEqual(self.call("finish",row,actual=3,output="17"),result)
        self.assertRaises(Refused,self.call,"finish",row,actual=4,output="17")
        self.assertEqual(sum(c["actual"] for c in self.snap()["calls"]),3)

    def test_cross_project_group_and_release(self):
        self.cfg["groups"]["pool"]["cap"]=10
        self.control("configure",**self.cfg)
        self.allocate(self.task("A"),"one")
        row=self.snap()["calls"][0]
        self.pid="other"
        self.register()
        k=self.task("B")
        self.assertEqual(self.allocate(k,"two")["status"],"排队")
        self.assertNotIn("one",[q["ticket"] for q in self.snap()["queue"]])
        self.pid="p"
        self.call("release",row,reason="取消未发")
        self.pid="other"
        self.assertEqual(self.control("allocate",task=k,ticket="two")["status"],"已分配")

    def test_pause_and_lower_cap(self):
        k=self.task()
        self.allocate(k,"a")
        row=self.snap()["calls"][0]
        self.control("pause",task=k,value=True)
        self.assertRaises(Refused,self.call,"dispatch",row)
        self.control("pause",task=k,value=False)
        self.control("limit",task=k,value=5)
        self.assertEqual(self.call("dispatch",row)["status"],"拒绝")
        self.assertRaises(Refused,self.call,"dispatch",row)

    def test_unknown_preserves_scene_until_reconciliation(self):
        k=self.task()
        self.allocate(k,"call")
        row=self.snap()["calls"][0]
        self.call("dispatch",row)
        self.checkpoint(row)
        self.switch(row)
        self.db=Board(self.root/"data")
        self.assertEqual(self.snap()["calls"][0]["status"],"待核账")
        self.assertEqual(self.allocate(k,"new")["status"],"排队")
        self.assertRaises(Refused,self.call,"dispatch",row)
        self.assertRaises(Refused,self.call,"finish",row,actual=1,output="迟到")
        self.call("reconcile",row,actual=4,evidence="核账号 77",outcome="已完成",output="17")
        new=self.control("allocate",task=k,ticket="new")
        self.assertEqual(new["leader"],"B")
        self.assertNotIn("checkpoints",self.snap("A")["tasks"][k])
        self.assertNotIn("曾超时",json.dumps(self.snap("C"),ensure_ascii=False))
        self.assertEqual(self.snap("B")["tasks"][k]["checkpoints"][-1]["next"],"乘4")
        self.assertRaises(Refused,self.checkpoint,row)

    def test_expiry_and_no_replacement(self):
        k=self.task("A")
        self.allocate(k,"e")
        row=self.snap()["calls"][0]
        self.finish(row)
        self.checkpoint(row)
        with self.db.tx(True) as c:
            s,_=self.db.load(c,self.pid,"owner")
            s["tasks"][k]["lease"]=0
            c.execute("UPDATE projects SET state=? WHERE pid=?",(json.dumps(s),self.pid))
        self.assertRaises(Refused,self.checkpoint,row)
        Runner(self.db,self.pid,{}).run_once()
        self.assertEqual(self.allocate(k,"next")["status"],"排队")
        item=self.snap()["tasks"][k]
        self.assertEqual((item["state"],item["holder"],item["checkpoints"][0]["progress"]),
                         ("等待处理",None,"17"))

    def test_digest_and_session(self):
        k=self.task()
        self.allocate(k,"e")
        row=self.snap()["calls"][0]
        self.finish(row)
        (self.root/"p/file").write_text("old")
        d=dict(task=k,epoch=row["epoch"],path="file")
        self.assertRaises(Refused,self.db.apply,"p","A","file",d,session="wrong")
        self.db.apply("p","A","file",d,session=row["session"])
        self.checkpoint(row)
        self.switch(row)
        (self.root/"p/file").write_text("changed")
        self.assertEqual(self.allocate(k,"next")["status"],"排队")
        self.assertIn("摘要不符",self.snap()["queue"][-1]["reason"])
        self.assertEqual(len(self.snap()["calls"]),1)

    def test_worker_replay_and_authority(self):
        k=self.task()
        sent=[]
        def reply(w):
            sent.append(w.call)
            return Answer("ok",4,{})
        with Service(self.db,self.pid) as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                owner=Client(server.url,server.issue("owner","client"))
                user=Client(server.url,server.issue("A","client"))
                self.assertRaises(ValueError,user.send,"enqueue",k,ticket="e")
                self.assertRaises(ValueError,owner.send,"allocate",k,ticket="e")
                event=threading.Event()
                with Background(server,{("local","M1"):reply},lambda row:event.set()):
                    self.assertEqual(sent,[])
                    owner.send("enqueue",k,ticket="e")
                    self.assertTrue(event.wait(5))
                    owner.send("enqueue",k,ticket="e")
            finally:server.shutdown()
        Runner(Board(self.db.home),"p",{("local","M1"):reply}).run_once()
        self.assertEqual(len(sent),1)
        self.assertEqual(len(self.snap()["calls"]),1)

    def test_levels_and_installed_capability(self):
        self.cfg["adapters"]["local"]["level"]="L1"
        self.control("configure",**self.cfg)
        k=self.task()
        self.assertRaises(Refused,self.control,"enqueue",task=k,ticket="manual",level="L0")
        self.control("enqueue",task=k,ticket="manual",level="L1")
        runner=Runner(self.db,"p",{("local","M2"):lambda w:Answer("test",0,{})})
        self.assertFalse(runner.run_once())
        self.assertEqual(runner.run_once(level="L1")[0]["actor"],"B")
        self.assertEqual(self.allocate(self.task("A"),"auto")["status"],"排队")

    def test_relay_from_frozen_receipt(self):
        k=self.task()
        self.enqueue(k,"step1")
        steps=[]
        def handle(w):
            steps.append((w.actor,w.model,w.epoch))
            if w.actor=="A":
                return Answer("23",3,{})
            self.assertEqual((w.checkpoint["progress"],w.checkpoint["next"]),("23","乘4"))
            return Answer(str(int(w.checkpoint["progress"])*4),4,{})
        runner=Runner(self.db,"p",{("local",m):handle for m in ("M1","M2")})
        a,=runner.run_once()
        runner.relay(a,a["output"],"乘4","额度用尽","step2")
        b,=runner.run_once()
        self.assertEqual(steps,[("A","M1",1),("B","M2",3)])
        self.assertEqual(b["output"],"92")
        self.assertRaises(Refused,self.db.apply,"p","A","submit",
                          dict(task=k,epoch=1,body="old"),session=a["session"])
        self.db.apply("p","B","submit",dict(task=k,epoch=3,body="92"),session=b["session"])
        self.assertFalse(runner.run_once())

    def test_user_wait_and_admission(self):
        self.cfg["actors"]["A"]["ready"]=int(time.time())+300
        self.cfg["actors"]["B"]["grant"]["tools"]=[]
        self.control("configure",**self.cfg)
        k=self.task()
        self.assertEqual(self.allocate(k,"available")["leader"],"C")
        self.assertEqual([x["reason"] for x in self.snap()["queue"][-1]["candidates"]],
                         [None,"尚未空闲","缺少授权或能力 tools"])
        path=self.root/"human"
        path.mkdir()
        self.pid="human"
        self.db.register(self.pid,path,{"A":member("Agent","授权","M1","local",time.time()+600),
                                       "R":dict(member(),ready=400)},cap=20)
        cfg=profiles()
        cfg["actors"]={"A":cfg["actors"]["A"]}
        self.control("configure",**cfg)
        k=self.task("A",deadline=100)
        self.assertEqual(self.allocate(k,"wait")["status"],"排队")
        self.assertEqual(self.snap()["calls"],[])

    def test_same_model_different_identities_limited_by_slots(self):
        self.cfg["groups"]["pool"]["slots"]=1
        self.control("configure",**self.cfg)
        jobs=[dict(job=x,write=x,minutes=50,after=[]) for x in "xy"]
        k=self.task("AC",jobs=jobs,shared=2,slots=2)
        self.assertEqual(len(self.allocate(k,"single")["calls"]),1)
        self.assertEqual(self.snap()["queue"][0]["candidates"][-1]["reason"],"共享槽已满")

    def test_unknown_result_stops_other_tickets_and_no_retry(self):
        k=self.task("A")
        self.enqueue(k,"first")
        hits=[]
        def broken(work):
            hits.append(work.call)
            raise TimeoutError("sensitive-placeholder")
        runner=Runner(self.db,"p",{("local","M1"):broken})
        self.assertRaises(TimeoutError,runner.run_once)
        second=self.task("C",jobs=[dict(job="other",write="other",minutes=20,after=[])])
        self.assertIn("待核账",self.allocate(second,"second")["reason"])
        row=self.snap()["calls"][0]
        self.assertEqual(row["status"],"待核账")
        self.assertNotIn("sensitive-placeholder",json.dumps(self.snap()))
        self.assertRaises(Refused,self.call,"reconcile",row,actual=0,evidence="1",outcome="未知")
        runner.run_once()
        self.assertEqual(len(hits),1)
        self.call("reconcile",row,actual=0,evidence="2",outcome="未执行")
        self.assertRaises(Refused,self.call,"dispatch",row)

    def test_legacy_timeout_and_reconcile(self):
        k=self.control("create",title="原有任务",executors=["A"])["task"]
        def failure():
            raise TimeoutError
        self.assertRaises(TimeoutError,self.db.invoke,"p","A",k,5,failure,"once","client")
        self.assertEqual(self.snap()["calls"][0]["status"],"待核账")
        self.control("reconcile",task=k,id="once",actual=3,outcome="成功",evidence="核账记录",output="17")
        self.assertEqual(self.snap()["calls"][0]["actual"],3)

    def test_cannot_issue_from_unavailable_session(self):
        k=self.task()
        self.enqueue(k,"first")
        self.control("configure",**self.cfg)
        self.assertEqual(self.snap()["queue"][0]["status"],"已撤销")
        self.assertRaises(Refused,self.control,"allocate",task=k,ticket="first")
        self.assertFalse(self.snap()["calls"])

    def test_same_identity_switch_requires_new_grant_and_epoch(self):
        k=self.task("A")
        self.allocate(k,"old")
        old=self.snap()["calls"][0]
        self.finish(old)
        self.checkpoint(old)
        self.switch(old)
        self.cfg["actors"]["A"]["model"]="M2"
        self.cfg["actors"]["A"]["grant"].update(model="M2",basis="仅 M2 专项")
        self.control("configure",**self.cfg)
        new=self.allocate(k,"again")
        self.assertEqual((new["leader"],new["epoch"]),("A",3))
        self.assertRaises(Refused,self.checkpoint,old,epoch=3)
        self.assertEqual(self.snap()["calls"][-1]["model"],"M2")

    def test_queue_quota_and_different_write_resources(self):
        self.cfg["groups"]["pool"]["max_calls"]=1
        self.control("configure",**self.cfg)
        self.allocate(self.task("A"),"first")
        self.finish(self.snap()["calls"][0])
        k=self.task("B",jobs=[dict(job="J2",write="文稿2",minutes=10,after=[])])
        self.assertEqual(self.allocate(k,"second")["reason"],"调用次数已耗尽")
        self.assertEqual(len(self.snap()["calls"]),1)

    def test_failed_send_releases_and_keeps_ledger(self):
        k=self.task("A")
        self.allocate(k,"first")
        row=self.snap()["calls"][0]
        self.call("release",row,reason="预检不可用")
        self.assertIsNone(self.snap()["tasks"][k]["holder"])
        self.assertEqual(self.allocate(k,"second")["leader"],"A")
        self.assertEqual(self.snap()["calls"][0]["actual"],0)

    def test_two_workers_take_same_event_once(self):
        k=self.task("A")
        self.allocate(k,"same")
        gate=threading.Barrier(2)
        hits=[]
        def attempt(_):
            runner=Runner(Board(self.db.home),self.pid,{("local","M1"):lambda w:
                    (hits.append(w.call),Answer("x",1,{}))[1]})
            gate.wait()
            return runner.run_once()
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(attempt,range(2)))
        self.assertEqual(len(hits),1)
        self.assertEqual(len(self.snap()["calls"]),1)

    def parallel_card(self,join=False):
        jobs=[dict(job=x,write=x+".txt",minutes=60,after=[]) for x in "xy"]
        if join:
            jobs.append(dict(job="z",write="z.txt",minutes=10,after=["x","y"]))
        return self.task("AB",slots=2,shared=2,jobs=jobs)

    def act(self,row,action,**data):
        return self.db.apply(self.pid,row["actor"],action,dict(task=row["task"],epoch=row["epoch"],**data),
                             session=row["session"])

    def test_team_output_and_scoped_contributions(self):
        k=self.parallel_card()
        self.allocate(k,"work")
        a,b=[self.finish(r) for r in self.snap()["calls"]]
        self.checkpoint(b)
        self.act(b,"submit",body="队员分工")
        for name in ("x.txt","y.txt"):
            (self.root/"p"/name).write_text(name)
        self.assertRaises(Refused,self.act,b,"file",path="x.txt")
        self.assertRaises(Refused,self.act,a,"file",path="y.txt")
        self.act(b,"file",path="y.txt")
        self.assertRaises(Refused,self.act,dict(b,session="wrong"),"checkpoint",progress="p",next="n")
        lead=self.snap("A")
        self.assertEqual(lead["calls"],[])
        team=lead["tasks"][k]["team_results"]
        self.assertEqual((team[1]["output"],team[1]["submission"],team[1]["checkpoint"]["next"]),
                         ("17","队员分工","乘4"))
        self.assertFalse({"actual","bound","session","usage","evidence"} & team[1].keys())
        self.assertNotIn("team_results",self.snap("R")["tasks"][k])
        self.assertEqual(self.snap()["tasks"][k]["holder"],"A")
        self.assertEqual(self.act(a,"submit",body="+".join(c["output"] for c in team))["state"],"待审查")
        self.assertRaises(Refused,self.act,b,"submit",body="late")

    def test_real_provider_session_separate_from_ticket(self):
        jobs=[dict(job=x,write=x+".txt",minutes=60,after=[]) for x in "xy"]
        k=self.task("AB",slots=2,shared=2,jobs=jobs,extra=["不同会话"])
        self.enqueue(k,"real")
        def provider(work):
            return Answer("17",0,{},execution_session="receipt-"+work.actor)
        runner=Runner(self.db,"p",{("local",m):provider for m in ("M1","M2")})
        runner.run_once()
        a,b=self.snap()["calls"]
        self.act(b,"submit",body="分工")
        f=self.act(a,"submit",body="汇总")["frozen"]
        data=dict(task=k,reason="核对",frozen=f)
        for session in (a["session"],b["session"],"receipt-A","receipt-B"):
            self.assertRaises(Refused,self.db.apply,"p","R","review",data,session=session)
        self.db.apply("p","R","review",data,session="other")
        self.assertRaises(Refused,self.db.apply,"p","R","accept",data,session="receipt-B")

    def test_managed_missing_receipt_requires_proof(self):
        k=self.task("A",extra=["不同会话"])
        self.allocate(k,"no-session")
        row,=self.snap()["calls"]
        pending=self.finish(row)
        self.assertEqual((pending["status"],pending["pending_output"]),("待核账","17"))
        evidence=dict(outcome="成功",actual=3,evidence="原回执")
        self.assertRaises(Refused,self.call,"reconcile",row,**evidence)
        done=self.call("reconcile",row,execution_session="receipt",**evidence)
        f=self.act(done,"submit",body="汇总")["frozen"]
        self.assertRaises(Refused,self.db.apply,"p","R","review",dict(task=k,reason="x",frozen=f),session="receipt")

    def test_multiple_confirmed_branch_failures_count_once(self):
        k=self.parallel_card()
        self.allocate(k,"failed")
        rows=self.snap()["calls"]
        self.assertEqual(len(rows),2)
        for row in rows:
            self.call("dispatch",row)
        for row in rows:
            self.call("reconcile",row,outcome="失败",actual=1,evidence="确认失败")
        g,=self.db.inspect("p","owner",k)["groups"]
        self.assertEqual((g["attempts"]["total"],g["attempts"]["failed"],g["attempts"]["rate"]),(1,1,0))
        self.assertEqual(g["total"],0)

    def test_manual_relay_cannot_promote_to_background(self):
        k=self.task("AB")
        self.control("enqueue",task=k,ticket="poll",level="L1")
        seen=[]
        def handle(w):
            seen.append(w.actor)
            return Answer("17",1,{})
        r=Runner(self.db,"p",{("local",m):handle for m in ("M1","M2")})
        row,=r.run_once("L1")
        self.assertEqual((row["level"],row["capability"]),("L1","L2"))
        r.relay(row,"17","next","quota","poll2")
        self.assertEqual(self.snap()["queue"][-1]["level"],"L1")
        with Service(self.db,"p") as server, Background(server,r.providers,lambda x:seen.append("callback")):
            self.assertEqual(seen,["A"])
        r.run_once("L1")
        self.assertEqual(seen,["A","B"])

    def test_inherited_files_after_second_checkpoint_and_freeze(self):
        k=self.task("AB")
        self.allocate(k,"first")
        a=self.finish(self.snap()["calls"][0])
        self.checkpoint(a)
        path=self.root/"p"/"a.txt"
        path.write_text("before")
        self.act(a,"file",path="a.txt")
        self.switch(a)
        self.allocate(k,"next")
        b=self.finish(self.snap()["calls"][-1])
        self.checkpoint(b)
        self.assertEqual(self.snap("B")["tasks"][k]["checkpoints"][0]["files"][0]["path"],"a.txt")
        path.write_text("after")
        self.assertRaises(Refused,self.checkpoint,b)
        self.assertRaises(Refused,self.act,b,"submit",body="ok")
        path.write_text("before")
        frozen=self.act(b,"submit",body="ok")["frozen"]
        path.write_text("after")
        self.assertRaises(Refused,self.db.apply,"p","R","review",dict(task=k,frozen=frozen,reason="ok"))
        path.write_text("before")
        self.db.apply("p","R","review",dict(task=k,frozen=frozen,reason="ok"))
        path.write_text("after")
        self.assertRaises(Refused,self.db.apply,"p","R","accept",dict(task=k,frozen=frozen,reason="ok"))

    def test_sibling_timeout_callback_and_reconcile_without_resend(self):
        k=self.parallel_card()
        self.enqueue(k,"work")
        seen=[]
        effects=[]
        gate=threading.Barrier(2)
        def compute(w):
            effects.append(w.actor)
            gate.wait(5)
            if w.actor=="A":
                raise TimeoutError("do not log")
            return Answer("B-ok",3,{})
        providers={("local",m):compute for m in ("M1","M2")}
        with Service(self.db,"p") as server, Background(server,providers,lambda row:seen.append(row["output"])) as bg:
            self.assertEqual(seen,["B-ok"])
            self.assertIn("TimeoutError",bg.errors)
        a,b=self.snap()["calls"]
        self.assertEqual((a["status"],b["delivery"]),("待核账","done"))
        self.call("reconcile",a,actual=2,evidence="proof",outcome="成功",output="A-ok")
        with Service(Board(self.db.home),"p") as server, Background(server,providers,lambda row:seen.append(row["output"])):
            self.assertEqual(seen,["B-ok","A-ok"])
        self.assertCountEqual(effects,["A","B"])

    def test_callback_exception_isolated_and_retry_only_callback(self):
        from unittest.mock import patch
        k=self.parallel_card()
        self.enqueue(k,"run")
        effects=[]
        seen=[]
        def compute(w):
            effects.append(w.actor)
            return Answer(w.actor,3,{})
        providers={("local",m):compute for m in ("M1","M2")}
        def callback(row):
            seen.append(row["actor"])
            if len(seen)==1:
                raise RuntimeError("test")
        runner=Runner(self.db,"p",providers)
        runner.run_once()
        self.assertEqual(runner.deliver(callback),["RuntimeError"])
        self.assertEqual(seen,["B","A"])
        with patch("time.time",return_value=time.time()+5):
            runner=Runner(Board(self.db.home),"p",providers)
            self.assertFalse(runner.run_once())
            self.assertEqual(runner.deliver(callback),[])
            runner.deliver(callback)
        self.assertEqual(seen,["B","A","B"])
        self.assertCountEqual(effects,["A","B"])

    def test_reconcile_bound_and_failed_authority(self):
        for outcome,charge in [("失败",2),("未执行",0)]:
            k=self.task("A")
            self.allocate(k,k)
            c=self.snap()["calls"][-1]
            self.call("dispatch",c)
            self.call("finish",c,actual=None)
            self.assertRaises(Refused,self.call,"reconcile",c,actual=999999,outcome="成功",output="bad",evidence="x")
            self.assertEqual(self.snap()["calls"][-1]["status"],"待核账")
            self.call("reconcile",c,actual=charge,outcome=outcome,evidence="x")
            t=self.snap()["tasks"][k]
            self.assertEqual((t["state"],t["holder"],t.get("session"),t["lease"]),("等待处理",None,None,0))
            self.assertRaises(Refused,self.act,c,"submit",body="arbitrary")

    def test_resolved_output_delivered_only_to_successor(self):
        k=self.task("AB")
        self.allocate(k,"1")
        c=self.snap()["calls"][0]
        self.call("dispatch",c)
        self.switch(c)
        self.call("reconcile",c,actual=2,evidence="private",outcome="成功",output="23")
        self.enqueue(k,"2")
        seen=[]
        def compute(w):
            seen.append(w.checkpoint["resolved"][0])
            return Answer(str(int(seen[-1]["output"])*4),3,{})
        row,=Runner(self.db,"p",{("local","M2"):compute}).run_once()
        self.assertEqual((row["actor"],row["output"]),("B","92"))
        self.assertFalse({"actual","evidence","session","bound"} & seen[0].keys())
        self.assertNotIn("checkpoints",self.snap("A")["tasks"][k])

    def test_atomic_relay_rollback_and_unrelated_open(self):
        k=self.task("AB")
        self.allocate(k,"one")
        a=self.finish(self.snap()["calls"][0])
        other=self.task("C",jobs=[dict(job="z",minutes=10,after=[],write="other")])
        self.allocate(other,"two")
        r=Runner(self.db,"p",{})
        for ticket in ("one","two","z"*97):
            self.assertRaises(Refused,r.relay,a,"17","next","quota",ticket)
            t=self.snap()["tasks"][k]
            self.assertEqual((t["holder"],t["epoch"],t.get("checkpoints")),("A",1,None))
        r.relay(a,"17","next","quota","three")
        self.assertEqual(self.snap()["queue"][-1]["status"],"排队")
        self.assertEqual(self.snap()["events"][-1]["action"],"relay")

    def test_plan_permissions_budget_pause_and_heartbeat(self):
        from unittest.mock import patch
        for field in ("data","skills","tools"):
            cfg=profiles()
            cfg["actors"]["A"]["grant"][field]=[]
            self.control("configure",**cfg)
            k=self.task("A")
            plan=self.snap()["tasks"][k]["plan"]
            self.assertFalse(plan["snapshot"]["authorized"])
            self.assertEqual(plan["mode"],"等待")
            self.assertTrue(plan["missing"] and plan["reevaluate_on"])
        self.control("configure",**profiles())
        def mode():
            return self.snap()["tasks"][k]["plan"]["mode"]
        self.assertNotEqual(mode(),"等待")
        self.control("limit",value=9)
        self.assertEqual(mode(),"等待")
        self.control("limit",value=10)
        self.control("pause",task=k,value=True)
        self.assertEqual(mode(),"等待")
        self.control("pause",task=k,value=False)
        self.db.apply("p","A","heartbeat",{})
        self.assertNotEqual(mode(),"等待")
        with patch("time.time",return_value=time.time()+40):
            self.assertEqual(mode(),"等待")
            self.db.apply("p","A","heartbeat",{})
            self.assertNotEqual(mode(),"等待")
        self.allocate(k,"reserved")
        self.control("limit",value=5)
        self.assertEqual(mode(),"等待")
        self.control("limit",value=10)
        self.assertNotEqual(mode(),"等待")
        self.control("pause",value=True)
        self.assertEqual(mode(),"等待")
        self.control("pause",value=False)
        self.assertNotEqual(mode(),"等待")

    def test_parallel_roots_then_join_with_inputs(self):
        k=self.parallel_card(join=True)
        self.enqueue(k,"join")
        gate=threading.Barrier(2)
        seen=[]
        def compute(w):
            seen.append(w.jobs)
            if w.jobs==("z",):
                self.assertCountEqual([c["output"] for c in w.inputs],["x","y"])
                return Answer("z",1,{})
            gate.wait(5)
            return Answer(w.jobs[0],1,{})
        r=Runner(self.db,"p",{("local",m):compute for m in ("M1","M2")})
        rows=r.run_once()
        self.assertEqual(len(rows),3)
        self.assertEqual(seen[-1],("z",))
        self.assertEqual(sum(c["actual"] for c in self.snap()["calls"]),3)

    def test_public_replay_while_sending_pending_and_restarted(self):
        k=self.task("A")
        entered=threading.Event()
        release=threading.Event()
        effects=[]
        def provider(w):
            effects.append(w.call)
            entered.set()
            if not release.wait(8):
                raise TimeoutError()
            return Answer("known result",None,{})
        providers={("local","M1"):provider}
        trace=[]
        def duplicate(client):
            response=client.send("enqueue",k,ticket="persistent-event")
            snap=client.read()
            self.assertEqual(len(snap["calls"]),1)
            trace.append((snap["tasks"][k]["state"],snap["calls"][0]["status"],response["status"]))
        with Service(self.db,"p") as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                client=Client(server.url,server.issue("owner","source"))
                with Background(server,providers) as bg:
                    client.send("enqueue",k,ticket="persistent-event")
                    try:
                        self.assertTrue(entered.wait(5))
                        duplicate(client)
                    finally:
                        release.set()
                    client.until(lambda s:s["calls"][0]["status"]=="待核账",timeout=8)
                    duplicate(client)
                    self.assertFalse(bg.errors)
            finally:
                server.shutdown()
        seen=[]
        with Service(Board(self.db.home),"p") as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                client=Client(server.url,server.issue("owner","restarted"))
                with Background(server,providers,lambda row:seen.append(row["output"])) as bg:
                    duplicate(client)
                    self.assertFalse(bg.errors)
            finally:
                server.shutdown()
        row,=self.snap()["calls"]
        self.assertFalse(self.snap("A")["tasks"][k]["team_results"])
        self.assertRaises(Refused,self.call,"reconcile",row,outcome="成功",actual=1,
                          output="unrelated result",evidence="offline")
        self.call("reconcile",row,outcome="成功",actual=1,evidence="offline")
        with Service(Board(self.db.home),"p") as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                client=Client(server.url,server.issue("owner","reopened"))
                with Background(server,providers,lambda row:seen.append(row["output"])) as bg:
                    duplicate(client)
                    self.assertFalse(bg.errors)
            finally:
                server.shutdown()
        self.assertEqual(trace,[("执行中","已发送","已分配"),("执行中","待核账","已分配"),
                                ("执行中","待核账","已分配"),("执行中","已结算","已处理")])
        self.assertEqual(seen,["known result"])
        self.assertEqual(effects,[row["id"]])
        self.assertEqual(sum(e["action"]=="dispatch" for e in self.snap()["events"]),1)
        print(json.dumps(dict(offline=True,public_replay=trace,provider_calls=len(effects),
                              deliveries=len(seen)),ensure_ascii=False))

    def test_fix_decision_replaces_checkpoint_and_reuses_path(self):
        task=self.task("A")
        path=self.root/"p/out.txt"
        path.write_text("old")
        self.allocate(task,"one")
        a=self.finish(self.snap()["calls"][0])
        self.act(a,"file",path="out.txt")
        self.checkpoint(a)
        p=self.control("propose",task=task,body="new decision")
        self.control("approve",task=task,proposal=p["proposal"])
        state=self.snap()
        self.assertEqual(state["files"][0]["obsolete"],"D001")
        self.assertEqual(len(state["tasks"][task]["old_checkpoints"]),1)
        for who,mid in state["tasks"][task]["notices"].items():
            for stage in (1,2,3):
                self.db.apply("p",who,"receipt",dict(task=task,id=mid,stage=stage))
        self.assertNotEqual(self.snap()["tasks"][task]["plan"]["mode"],"等待")
        plan=self.allocate(task,"two")
        self.assertEqual(plan["status"],"已分配",plan)
        b=self.finish(self.snap()["calls"][-1])
        self.assertRaises(Refused,self.act,b,"file",path="out.txt")
        path.write_text("updated")
        self.act(b,"file",path="out.txt")
        self.checkpoint(b)
        self.assertEqual([f["id"] for f in self.snap()["tasks"][task]["checkpoints"][0]["files"]],[2])
        frozen=self.act(b,"submit",body="updated")["frozen"]
        for op in ("review","accept"):
            self.db.apply("p","R",op,dict(task=task,frozen=frozen,reason="ok"))
        self.assertEqual([f["version"] for f in self.snap()["files"]],[1,2])

    def start_pair(self):
        task=self.parallel_card()
        self.allocate(task,"pair")
        a,b=self.snap()["calls"]
        self.call("dispatch",a)
        self.call("dispatch",b)
        return task,a,b

    def assert_drained(self,task,b):
        runner=Runner(Board(self.db.home),"p",{})
        delivered=[]
        def save(row):
            self.act(row,"submit",body="分工成稿")
            delivered.append(row["output"])
        self.assertFalse(runner.deliver(save))
        self.assertFalse(runner.deliver(save))
        self.assertEqual(delivered,["REAL_B_OUTPUT"])
        s=self.snap()
        t=s["tasks"][task]
        self.assertEqual((t["state"],t["epoch"],t["holder"],s["queue"][0]["status"]),
                         ("等待处理",2,None,"需检查"))
        self.assertEqual(s["calls"][1]["delivery"],"done")
        result=t["checkpoints"][-1]["results"][0]
        self.assertEqual((result["submission"],result["output"]),("分工成稿","REAL_B_OUTPUT"))
        self.assertRaises(Refused,self.act,b,"submit",body="late")

    def test_fix_failed_sibling_while_running(self):
        task,a,b=self.start_pair()
        self.call("reconcile",a,outcome="失败",actual=2,evidence="receipt")
        self.assertEqual(self.snap()["calls"][1]["status"],"已发送")
        self.call("finish",b,actual=2,output="REAL_B_OUTPUT")
        self.assertRaises(Refused,self.act,a,"submit",body="bad")
        self.assert_drained(task,b)

    def test_fix_failed_sibling_with_pending_callback(self):
        task,a,b=self.start_pair()
        self.call("finish",a,actual=None)
        self.call("finish",b,actual=2,output="REAL_B_OUTPUT")
        self.call("reconcile",a,outcome="未执行",actual=0,evidence="receipt")
        self.assertEqual(self.snap()["calls"][1]["delivery"],"pending")
        self.assert_drained(task,b)

    def test_fix_release_while_sibling_sends_and_waits_for_cost(self):
        task=self.parallel_card()
        self.allocate(task,"pair")
        a,b=self.snap()["calls"]
        self.call("dispatch",b)
        Runner(self.db,"p",{}).run_once()
        self.assertEqual(self.snap()["calls"][0]["status"],"已核销")
        self.call("finish",b,actual=None,output="REAL_B_OUTPUT")
        self.assertEqual(self.snap()["calls"][1]["pending_output"],"REAL_B_OUTPUT")
        self.call("reconcile",b,outcome="已完成",actual=2,evidence="receipt")
        self.assert_drained(task,b)

    def test_fix_failure_during_callback_and_deferred_ack(self):
        from unittest.mock import patch
        task,a,b=self.start_pair()
        self.call("finish",b,actual=2,output="REAL_B_OUTPUT")
        def retry(row):
            self.call("reconcile",a,outcome="失败",actual=1,evidence="receipt")
            raise RuntimeError("retry")
        runner=Runner(self.db,"p",{})
        self.assertEqual(runner.deliver(retry),["RuntimeError"])
        self.assertEqual(self.snap()["calls"][1]["delivery"],"pending")
        with patch("time.time",return_value=time.time()+4):
            self.assert_drained(task,b)

    def test_fix_review_projection_and_freeze(self):
        task=self.task("AB",jobs=[dict(job=x,write=x,minutes=60,after=[]) for x in "xy"],
                       slots=2,shared=2,decider="C")
        self.allocate(task,"pair")
        a,b=[self.finish(r) for r in self.snap()["calls"]]
        self.checkpoint(b)
        self.act(b,"submit",body="B稿")
        self.checkpoint(a)
        frozen=self.act(a,"submit",body="汇总")["frozen"]
        for who in ("R","C"):
            s=self.snap(who)
            self.assertEqual(s["calls"],[])
            t=s["tasks"][task]
            self.assertEqual(t["team_results"][1]["submission"],"B稿")
            self.assertNotIn("failed",t["team_results"][1]["checkpoint"])
            self.assertEqual(t["checkpoints"][0]["progress"],"17")
            for row in t["team_results"]:
                self.assertFalse({"session","actual","bound","usage","evidence","receipt"} & row.keys())
        with self.db.tx(True) as c:
            s,_=self.db.load(c,"p","owner")
            s["calls"][1]["output"]="wrong"
            c.execute("UPDATE projects SET state=? WHERE pid=?",(json.dumps(s),"p"))
        self.assertRaises(Refused,self.db.apply,"p","R","review",dict(task=task,frozen=frozen,reason="ok"))

    def test_fix_shared_peak_and_independent_branch(self):
        jobs=[dict(job=x,write=x,minutes=m,after=deps) for x,m,deps in
              [("x",60,[]),("y",100,[]),("z",20,["x"])]]
        task=self.task("ABC",slots=3,shared=3,jobs=jobs)
        self.allocate(task,"graph")
        rows=self.snap()["calls"]
        self.assertEqual(len(rows),3)
        self.assertEqual(rows[2]["requires"],[rows[0]["id"]])
        slow=threading.Event()
        downstream=threading.Event()
        def provider(work):
            if work.jobs==("x",):
                self.assertTrue(slow.wait(4))
            if work.jobs==("y",):
                slow.set()
                self.assertTrue(downstream.wait(4))
            if work.jobs==("z",):
                self.assertEqual([x["output"] for x in work.inputs],["x"])
                downstream.set()
            return Answer(work.jobs[0],1,{})
        runner=Runner(self.db,"p",{("local",m):provider for m in ("M1","M2")})
        result=runner.run_once()
        self.assertEqual((len(result),runner.errors),(3,[]))

    def test_fix_four_sequential_ranks_use_one_slot(self):
        from board import Operation
        from dispatch import Scheduler
        jobs=[dict(job=str(i),write="shared",minutes=10,after=[str(i-1)] if i else []) for i in range(4)]
        task=self.task("ABCR",independent=False,reviewer="owner",slots=4,shared=4,jobs=jobs)
        with self.db.tx() as c:
            state,_=self.db.load(c,"p","owner")
        op=Operation(state,self.root/"p","owner","scheduler",True)
        op.key=task
        scheduler=Scheduler(op)
        t=state["tasks"][task]
        choices=scheduler.candidates(t,"L2",None)
        mode="协作并行"
        plan=dict(mode=mode,candidates=[dict(mode=mode,jobs=[[str(i),who,i*10,i*10+10]
                        for i,who in enumerate("ABCR")])])
        _,batches=scheduler.batches(t,choices,plan)
        self.assertEqual([v[0] for v in batches],[0,1,2,3])

    def test_fix_both_success_labels_require_output(self):
        task=self.task("A")
        self.allocate(task,"one")
        row=self.snap()["calls"][0]
        self.call("dispatch",row)
        self.call("finish",row,actual=None)
        for outcome in ("成功","已完成"):
            self.assertRaises(Refused,self.call,"reconcile",row,outcome=outcome,actual=1,evidence="proof")
        self.call("reconcile",row,outcome="已完成",actual=1,evidence="proof",output="real")
        self.assertEqual(self.snap()["calls"][0]["output"],"real")

    def test_fix_legacy_nonholder_failure_and_submit(self):
        task=self.control("create",title="legacy",executors=["A","B"])["task"]
        epoch=self.db.apply("p","A","claim",dict(task=task))["epoch"]
        self.control("reserve",task=task,id="legacy",bound=10)
        self.control("start",task=task,id="legacy")
        self.control("settle",task=task,id="legacy",actual=None,usage={})
        fields=dict(task=task,epoch=epoch,body="unverified")
        self.assertRaises(Refused,self.db.apply,"p","A","submit",fields)
        for outcome in ("成功","已完成"):
            self.assertRaises(Refused,self.control,"reconcile",task=task,id="legacy",actual=3,
                              outcome=outcome,evidence="receipt")
        self.control("reconcile",task=task,id="legacy",actual=3,outcome="失败",evidence="receipt")
        self.assertIsNone(self.snap()["tasks"][task]["holder"])
        self.assertRaises(Refused,self.db.apply,"p","A","submit",fields)

    def test_fix_worker_failure_during_provider_call(self):
        task=self.parallel_card()
        self.enqueue(task,"pair")
        entered=threading.Barrier(3)
        allow_return=threading.Event()
        def invoke(w):
            entered.wait(5)
            if w.actor=="A":
                raise TimeoutError("offline")
            self.assertTrue(allow_return.wait(6))
            return Answer("REAL_B_OUTPUT",3,{})
        r=Runner(self.db,"p",{("local",m):invoke for m in ("M1","M2")})
        with ThreadPoolExecutor(1) as pool:
            result=pool.submit(r.run_once)
            entered.wait(5)
            try:
                deadline=time.monotonic()+4
                while True:
                    a,b=self.snap()["calls"]
                    if a["status"]=="待核账":
                        break
                    self.assertLess(time.monotonic(),deadline)
                    time.sleep(.01)
                self.call("reconcile",a,outcome="失败",actual=1,evidence="offline")
            finally:
                allow_return.set()
            self.assertEqual([x["output"] for x in result.result()],["REAL_B_OUTPUT"])
        self.assertEqual(r.errors,["TimeoutError"])
        self.assert_drained(task,b)

    def test_fix_legacy_unverified_result_then_success(self):
        task=self.control("create",title="legacy",executors=["A"])["task"]
        epoch=self.db.apply("p","A","claim",dict(task=task))["epoch"]
        self.assertRaises(Refused,self.db.invoke,"p","A",task,10,lambda:("",2,{}),"empty","local")
        row,=self.snap()["calls"]
        self.assertEqual(row["status"],"待核账")
        self.assertRaises(Refused,self.call,"reconcile",row,outcome="已完成",actual=2,evidence="p",output=" ")
        self.call("reconcile",row,outcome="成功",actual=2,evidence="proof",output="verified")
        result=self.db.apply("p","A","submit",dict(task=task,epoch=epoch,body="verified"))
        self.assertEqual(result["state"],"待审查")

    def test_fix_non_signer_cannot_read_frozen_material(self):
        task=self.task("A",watchers=["C"])
        self.allocate(task,"one")
        row=self.finish(self.snap()["calls"][0])
        self.checkpoint(row)
        frozen=self.act(row,"submit",body="summary")["frozen"]
        self.assertNotIn("team_results",self.snap("C")["tasks"][task])
        self.assertNotIn("checkpoints",self.snap("C")["tasks"][task])
        self.assertEqual(self.snap("R")["tasks"][task]["team_results"][0]["output"],"17")
        self.assertRaises(Refused,self.db.apply,"p","R","submit",
                          dict(task=task,body="change",epoch=row["epoch"]))
        self.db.apply("p","R","review",dict(task=task,frozen=frozen,reason="ok"))
        self.assertEqual(self.snap("R")["tasks"][task]["team_results"][0]["output"],"17")
