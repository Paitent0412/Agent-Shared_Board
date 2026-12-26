"""AgentBoard · 单机领域服务。项目快照、事件和请求回执在同一 SQLite 事务提交。"""
import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from planner import evaluate
from integration import Refused, require, Workspace, validate_graph
import dispatch
import roundtable
import knowledge
import playback
import review
import portal
import bindings
import exchange

OWNER = "owner"
END = ("已完成", "已取消")
STAGES = ("入库", "送达", "处理", "确认")
FINANCE_ACTIONS = frozenset(("limit", "pause", "reserve", "start", "settle"))
INTERNAL = dispatch.PRIVATE | {"reserve","start","settle","host_issue"} | bindings.ACTIONS | exchange.ACTIONS


def restrict_finance(state, actor):
    """仅处理已按任务过滤的读取副本。成员只获得本人需要跟进的任务号。"""
    state["reconciliation_tasks"] = [
        c["task"] for c in state["calls"] if c["actor"] == actor and c["status"] == "待核账"
    ]
    state["calls"] = []
    state.pop("cap")
    paused = state.pop("paused")
    for task in state["tasks"].values():
        task_paused = task.pop("paused")
        task["work_enabled"] = not (paused or task_paused)
        for key in ("cap", "effort", "shared", "slots"):
            task.pop(key, None)
        plan = task["plan"]
        plan.pop("snapshot", None)
        for candidate in plan["candidates"]:
            candidate.pop("cost", None)


def string(value, limit=4000):
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit, "文本为空或过长")
    return value.strip()


def amount(value):
    require(type(value) is int and 0 <= value <= 10**12, "金额未知或超出范围，使用非负整数微元")
    return value


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(packed(value).encode()).hexdigest()


def artifact(root, name):
    require(isinstance(name, str) and name and not any(c in name for c in ":\\\0")
            and all(s not in ("", ".", "..") and s.rstrip(" .") == s for s in name.split("/")),
            "仅允许项目内相对路径，使用 / 分隔")
    base = Path(root)
    try:
        target = (base / name).resolve(strict=True)
        require(target.is_relative_to(base) and target.is_file(), "文件路径越界或无效")
        with target.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, RuntimeError):
        raise Refused("成果文件不可读或已缺失") from None


def member(kind="人", grant="本机项目负责人", model=None, adapter=None, until=None):
    return dict(kind=kind, grant=grant, model=model, adapter=adapter, until=until,
                available=True, ready=0, authorized=True)


def check_member(s, who):
    m = s["members"].get(who)
    require(m and m["authorized"] and m["available"] and m["grant"] and
            (m["until"] is None or m["until"] > time.time()), "身份未授权、不可用或已过期")
    return m


def recommendation(s, t, candidates=None):
    if t.get("needs") and candidates is None:
        op=Operation(s,None,OWNER,"preview",True)
        op.key=t["id"]
        return dispatch.Scheduler(op).preview(t)
    def role(who):
        if not who:
            return None
        x = dict(s["members"][who], id=who)
        if x["until"] is not None and x["until"] <= time.time():
            x["available"] = False
        return x
    ids = [i for i in (t["executors"] if candidates is None else candidates)
           if role(i)["available"] and role(i)["authorized"]]
    r = role(t["reviewer"])
    if t["independent"] and r:
        ids = [i for i in ids if i != r["id"]]
    jobs = t["jobs"]
    needs=t.get("needs")
    allowed=bool(ids) and all(dispatch.permitted(s,t,key) for key in [*ids,t["reviewer"],t["decider"]])
    x = dict(rule="M07-1.0", goal=t["title"], criteria=t["criteria"], jobs=jobs,
             data=needs["data"] if needs else "仅本地", authorized=allowed, slots=t["slots"], shared={"limit":t["shared"]},
             executors=ids, decision=role(t["decider"]), review=r if t["independent"] else None,
             mandatory=t["independent"], linked=t["linked"], prepare=10, split=5, communication=5,
             sync=5, integration=10, retest=5, review_minutes=5, deadline=t["deadline"],
             budget=t["effort"], unit="虚拟点")
    plan=dict(evaluate(x),snapshot=x)
    if needs:
        plan.update(missing=[],reevaluate_on=["授权、能力或心跳变化","人员空闲或占用","额度、暂停或核账变化",
                                            "前置任务、决定、检查点或写区变化","入队与实际派发前"])
    return plan


class Board:
    def __init__(self, data):
        self.home = Path(data).resolve()
        self.db = self.home/"db"/"board.sqlite3"
        self.db.parent.mkdir(parents=True, exist_ok=True)
        (self.home/"config").mkdir(exist_ok=True)
        with self.tx() as c:
            c.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS projects(pid TEXT PRIMARY KEY, root TEXT UNIQUE, state TEXT);
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, pid TEXT, task TEXT,
                    actor TEXT, at REAL, action TEXT, detail TEXT);
                CREATE INDEX IF NOT EXISTS timeline ON events(pid,seq);
                CREATE TABLE IF NOT EXISTS receipts(pid TEXT, actor TEXT, rid TEXT, fingerprint TEXT,
                    result TEXT, PRIMARY KEY(pid,actor,rid));
            """)

    @contextmanager
    def tx(self, write=False):
        c = sqlite3.connect(self.db, timeout=12, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    def register(self, pid, root, members=None, title=None, cap=None):
        base = Path(root).resolve(strict=True)
        require(base.is_dir() and os.access(base, os.R_OK | os.W_OK), "项目目录不可读写")
        require(not (self.home.is_relative_to(base) or base.is_relative_to(self.home)), "数据目录与项目重叠")
        require((base/"Workflow").resolve().is_relative_to(base), "Workflow 路径越界")
        members = {**(members or {}), OWNER:member()}
        for key, m in members.items():
            string(key, 64)
            require(m["kind"] in ("Agent", "人") and m["grant"] and
                    (m["kind"]=="人" or (m["model"] and m["adapter"] and m["until"])), "主体资料不完整")
        state = dict(id=pid, title=title or base.name, members=members, tasks={}, messages=[],
                     cursor={}, heartbeats={}, calls=[], cap=None if cap is None else amount(cap),
                     paused=False, decisions=[], proposals=[], knowledge=[], files=[])
        with self.tx(True) as c:
            for row in c.execute("SELECT root FROM projects"):
                other = Path(row["root"])
                require(not (base.is_relative_to(other) or other.is_relative_to(base)), "项目目录重叠")
            c.execute("INSERT INTO projects VALUES(?,?,?)", (pid,str(base),packed(state)))
        return pid

    def load(self, c, project, actor):
        row = c.execute("SELECT root,state FROM projects WHERE pid=?", (project,)).fetchone()
        require(row, "项目不存在或无权限")
        s = json.loads(row["state"])
        check_member(s, actor)
        return s, row["root"]

    def generation(self,project,actor):
        with self.tx() as c:
            state = self.load(c,project,actor)[0]
            require(actor not in state.get("bindings",{}), "运行绑定不签发客户端入口")
            return portal.generation(state,actor)

    @staticmethod
    def refresh(c,s,root):
        pending=[t for t in s["tasks"].values() if t.get("needs") and t["state"] in ("等待处理","待认领","执行中")]
        if not pending:
            return
        op=Operation(s,root,OWNER,"plan",True)
        op.peer_calls=[call for row in c.execute("SELECT state FROM projects WHERE pid<>?",(s["id"],))
                       for call in json.loads(row["state"])["calls"] if call.get("group")]
        for t in pending:
            op.key=t["id"]
            if t["state"]=="执行中":
                dispatch.Scheduler(op).reassess_active(t)
            else:
                op.plan(t)

    def inspect(self, project, actor, task=None, *, generation=None, through=None, query=None, history=False):
        with self.tx() as c:
            c.execute("PRAGMA query_only=ON")
            s, root = self.load(c, project, actor)
            require(actor==OWNER or generation in (None,portal.generation(s,actor)), "授权已更新，请重新接入")
            allowed = {i for i,t in s["tasks"].items() if actor in t["members"] and dispatch.permitted(s,t,actor)}
            if task:
                require(task in allowed, "无权读取该任务")
                allowed = {task}
            if query is not None:
                if history:
                    require(task and actor in (OWNER,s["tasks"][task]["decider"],s["tasks"][task]["reviewer"]),
                            "仅负责人及签署人可按任务追溯")
                cmd = Operation(s, root, actor, "", False)
                return list(knowledge.select(cmd, allowed, history, query))
            require(through is None or type(through) is int and 0 <= through < 2**63, "无效序号")
            rows = c.execute("SELECT * FROM events WHERE pid=? AND (? IS NULL OR seq<=?) ORDER BY seq",
                             (project, through, through))
            return playback.replay(rows, s, allowed, actor, FINANCE_ACTIONS | dispatch.CONTROL)

    def snapshot(self, project, actor=OWNER, after=0, task=None, *, generation=None):
        with self.tx() as c:
            s, root = self.load(c, project, actor)
            require(actor==OWNER or generation in (None,portal.generation(s,actor)), "授权已更新，请重新接入")
            self.refresh(c,s,root)
            s.pop("network",None)
            allowed = {i for i,t in s["tasks"].items() if actor in t["members"] and dispatch.permitted(s,t,actor)}
            if task:
                require(task in allowed, "无权读取该任务")
                allowed = {task}
            s["knowledge"] = list(knowledge.select(Operation(s,root,actor,"",False), allowed))
            for key in allowed:
                roundtable.project(s["tasks"][key],actor,time.time())
            Workspace.visible(s, allowed, actor)
            dispatch.visible(s,actor,allowed)
            s["tasks"] = {k:v for k,v in s["tasks"].items() if k in allowed}
            for kind in ("knowledge","files","decisions","proposals","messages","calls"):
                s[kind] = [x for x in s[kind] if x["task"] in allowed]
            s["messages"] = [m for m in s["messages"] if actor in (OWNER,m["sender"],m["to"])]
            if actor != OWNER:
                restrict_finance(s, actor)
                for t in s["tasks"].values():
                    if "notices" in t:
                        t["notices"]={k:v for k,v in t["notices"].items() if k==actor}
            for f in s["files"]:
                try:
                    f["integrity"] = "一致" if artifact(root,f["path"]) == f["sha256"] else "已替换"
                except Refused:
                    f["integrity"] = "缺失或越界"
            s["cursor"] = s["cursor"].get(actor,0)
            portal.project(s,actor)
            bindings.project(s,actor,allowed)
            s["me"] = actor
            s["events"] = []
            for row in c.execute("SELECT * FROM events WHERE pid=? AND seq>? ORDER BY seq",(project,after)):
                if actor != OWNER and row["action"] in FINANCE_ACTIONS | dispatch.CONTROL:
                    continue
                e = dict(row)
                e["detail"] = json.loads(e["detail"])
                e["detail"].pop("playback", None)
                if e["task"] and e["task"] not in allowed:
                    continue
                if actor not in (OWNER,e["actor"]) and e["detail"].get("private") not in (None,actor):
                    continue
                s["events"].append(e)
            return s

    @staticmethod
    def _review_packet(c, s, actor, task):
        t = s["tasks"].get(task)
        require(t and actor==t["reviewer"] and dispatch.permitted(s,t,actor), "无权复核")
        require(t["state"] in ("待审查","待验收"), "无待复核的冻结版本")
        rows = c.execute("SELECT * FROM events WHERE pid=? ORDER BY seq",(s["id"],))
        visible = playback.replay(rows,s,{task},actor,FINANCE_ACTIONS | dispatch.CONTROL)["events"]
        # 本次复核调用会在取包后结算，财务事件不进入业务复核包。
        events = [event for event in visible if event["action"] not in FINANCE_ACTIONS]
        packet = dict(project=s["id"],task=task,reviewer=actor,state=t["state"],
                      frozen=t["frozen"],submission=t["submission"],criteria=t["criteria"],events=events)
        return dict(packet,trace=digest(packet))

    def review_packet(self, project, actor, task):
        with self.tx() as c:
            c.execute("PRAGMA query_only=ON")
            s, _ = self.load(c,project,actor)
            return self._review_packet(c,s,actor,task)

    def record_verdict(self, packet, reply, session, rid=None):
        """受信宿主完成费用核对后，用本次回执会话提交意见。退回是正常结果。"""
        require(review.session_key(session), "缺少实际复核会话")
        body = dict(packet)
        trace = body.pop("trace",None)
        require(trace==digest(body), "复核材料已更改")
        action, reason = review.verdict(reply)
        return self.apply(packet["project"],packet["reviewer"],action,
                          dict(task=packet["task"],frozen=packet["frozen"],trace=trace,reason=reason),
                          rid=rid,session=session)

    def apply(self, project, actor, action, data, rid=None, session="local", *, internal=False,generation=None):
        # 私有入账的结果也不能通过客户端重放请求编号读取。
        require(isinstance(data,dict),"请求格式无效")
        if action in INTERNAL:
            require(internal, "不接受客户端直接入账")
        rid = string(rid or uuid.uuid4().hex,128)
        session = string(session,256)
        fp = digest([action,data,session] if action in review.WRITES | {"claim","review","accept","return"}
                    else [action,data])
        with self.tx(True) as c:
            s, root = self.load(c, project, actor)
            require(actor==OWNER or generation in (None,portal.generation(s,actor)), "授权已更新，请重新接入")
            if actor!=OWNER and data.get("task") in s["tasks"]:
                require(dispatch.permitted(s,s["tasks"][data["task"]],actor),"任务数据未授权")
            prev = c.execute("SELECT * FROM receipts WHERE pid=? AND actor=? AND rid=?",
                             (project,actor,rid)).fetchone()
            if prev:
                require(prev["fingerprint"]==fp, "请求编号已用于其他内容")
                return json.loads(prev["result"])
            if action == "heartbeat":
                s["heartbeats"][actor] = time.time()
                self.refresh(c,s,root)
                result = {}
            else:
                cmd = Operation(s,root,actor,session,internal)
                if action in ("allocate","dispatch","create","reopen","exchange_take"):
                    cmd.peer_calls=[call for row in c.execute("SELECT state FROM projects WHERE pid<>?",(project,))
                                    for call in json.loads(row["state"])["calls"] if call.get("group")]
                before = playback.frames(cmd)
                if action in ("review","accept","return"):
                    task = data["task"]
                    t = s["tasks"].get(task)
                    require(t and actor==t["reviewer"], "未获该任务的签署授权")
                    if "不同会话" in t["extra"]:
                        review.recover(c,s,t)
                    if "trace" in data:
                        packet = self._review_packet(c,s,actor,task)
                        require(packet["trace"]==data["trace"],"回放已变更，请重新复核")
                result = cmd.run(action,data)
                if action in review.WRITES:
                    t = s["tasks"][cmd.key]
                    require("不同会话" not in t["extra"] or review.session_key(session), "请提供实际贡献会话")
                    review.contribute(t,actor,session,s["members"][actor]["model"],action)
                if action in ("configure","limit","pause","enqueue","reconcile","release","finish","handoff","relay"):
                    self.refresh(c,s,root)
                detail = dict(cmd.audit, session=session, result=result,
                              playback=playback.record(cmd,before,action,data,result))
                c.execute("INSERT INTO events(pid,task,actor,at,action,detail) VALUES(?,?,?,?,?,?)",
                          (project,cmd.key,actor,time.time(),action,packed(detail)))
                c.execute("INSERT INTO receipts VALUES(?,?,?,?,?)",(project,actor,rid,fp,packed(result)))
            c.execute("UPDATE projects SET state=? WHERE pid=?", (packed(s),project))
            return result

    def invoke(self, project, actor, task, bound, provider, call_id, session, *, retry_of=None):
        """仅受信运行程序持有此入口。未知结果保留待核账，不重放外部调用。"""
        info = dict(task=task, bound=bound, id=call_id, retry_of=retry_of)
        result = self.apply(project,actor,"reserve",info,session=session,internal=True)
        require(result["status"]=="在途", result.get("reason","停派"))
        # 在实际派发的事务内重查上限，覆盖预检后用户调低预算的情况。
        dispatch = self.apply(project,actor,"start",dict(task=task,id=call_id),session=session,internal=True)
        require(dispatch["status"]=="已发送",dispatch.get("reason","停派"))
        try:
            answer = tuple(provider())
            require(len(answer) in (3,4),"回执格式无效")
            output, actual, usage = answer[:3]
            execution = answer[3] if len(answer)==4 else None
        except Exception:
            self.apply(project,actor,"settle",dict(task=task,id=call_id,actual=None,usage={}),
                       session=session,internal=True)
            raise
        receipt = self.apply(project,actor,"settle",dict(task=task,id=call_id,actual=actual,usage=usage,
                             execution_session=execution,
                             output=output if isinstance(output,str) else None),
                             session=session,internal=True)
        require(receipt["status"]=="已结算","费用待核账，结果暂不释放")
        return output

class Operation:
    def __init__(self, state, root, actor, session, internal):
        self.s, self.root, self.a = state, root, actor
        self.session, self.internal = session, internal
        self.audit, self.key = {}, None
        self.tasks = state["tasks"]
        self.peer_calls=[]

    def recommend(self,t,actors):
        return recommendation(self.s,t,actors)

    def release_workspace(self,t):
        Workspace(self).release(t)

    def checkpoint_files(self,t):
        # 合并整条有效接力链，也覆盖旧版检查点仅记录本代文件的情况。
        refs={f["id"]:f for point in t.get("checkpoints",[]) for f in point["files"]}
        decision=self.decision(t)
        for f in self.s["files"]:
            # 新决定批准到下一次分配之间，旧成果仍与任务同版本，但只能用于审计。
            if (f["task"]==t["id"] and f["version"]==t["version"]
                    and not f.get("obsolete") and f["decision"]==decision):
                refs[f["id"]]=dict(id=f["id"],path=f["path"],sha256=f["sha256"])
        return list(refs.values())

    def validate_checkpoint(self,t):
        decision=self.decision(t)
        for point in t.get("checkpoints",[]):
            require(point["decision"]==decision,"检查点决定已过期")
        for ref in self.checkpoint_files(t):
            f=next((v for v in self.s["files"] if v["task"]==t["id"] and v["id"]==ref["id"]),None)
            require(f and not f.get("obsolete") and f["decision"]==decision
                    and f["path"]==ref["path"] and f["sha256"]==ref["sha256"]
                    and artifact(self.root,f["path"])==ref["sha256"],"检查点文件摘要不符")

    def owner(self):
        require(self.a==OWNER, "仅项目负责人可执行")

    def signer(self, t, role):
        require(self.a==t[role], "未获该任务的签署授权")
        m = check_member(self.s,self.a)
        return dict(id=self.a, kind=m["kind"], grant=m["grant"], model=m["model"],
                    adapter=m["adapter"], session=self.session, at=time.time(), version=t["version"])

    def active(self, t, d):
        require(self.internal or not t.get("remote"),"节点执行权仅限受信通道")
        require(t["state"]=="执行中" and t["holder"]==self.a and type(d.get("epoch")) is int
                and t["epoch"]==d["epoch"]
                and (not t.get("needs") or t.get("session")==self.session)
                and t["lease"]>time.time(), "无有效执行权或代次已过期")

    def create(self, d):
        d = portal.creation(self,d)
        key = self.key = f"T{len(self.tasks)+1:03}"
        parent = d.get("parent") or None
        deps = list(dict.fromkeys(d.get("depends",[])))
        require(key not in deps, "前置依赖成环")
        require(all(i in self.tasks for i in deps), "前置任务不存在")
        if parent:
            require(parent in self.tasks and self.tasks[parent]["state"] not in (*END,"待审查","待验收"),
                    "父卡不存在或已冻结")
        people = list(dict.fromkeys(d.get("executors",[OWNER])))
        require(people, "至少指定一名执行者")
        decider, reviewer = d.get("decider",OWNER), d.get("reviewer",OWNER)
        members = sorted({*people,OWNER,decider,reviewer,*d.get("watchers",[])})
        require(all(k in self.s["members"] and not self.s["members"][k].get("deleted")
                    for k in members), "存在未登记或已删除身份")
        independent = bool(d.get("independent",False))
        jobs = d.get("jobs") or [dict(job="J1",write="文稿",minutes=20,after=[])]
        seen = set()
        for j in jobs:
            require(j["job"] not in seen and set(j["after"]) <= seen and j["write"] and
                    type(j["minutes"]) is int and 0 < j["minutes"] <= 100000, "工时或依赖无效")
            seen.add(j["job"])
        t = dict(id=key,title=string(d["title"],120),criteria=string(d.get("criteria","逐项核对成果")),
                 parent=parent,depends=deps,state="待评估",epoch=0,holder=None,lease=0,
                 executors=people,decider=decider,reviewer=reviewer,members=members,
                 independent=independent,basis=string(d.get("basis","本机普通任务，允许自检") if not independent
                                                      else d.get("basis","必须排除全部执行贡献者")),
                 extra=d.get("extra",[]),version=0,contributors=[],jobs=jobs,slots=d.get("slots",1),
                 shared=d.get("shared",1),linked=bool(d.get("linked")),deadline=d.get("deadline",1440),
                 effort=d.get("effort",10000),cap=None,paused=False,reason="",frozen=None,
                 current=None,progress="尚未开始",created=time.time(),signatures=[],tracked_sessions=True)
        require(set(t["extra"]) <= {"不同型号","不同会话"} and (independent or not t["extra"]), "加严规则无效")
        for field in ("slots","shared","deadline","effort"):
            amount(t[field])
        inherit = d.get("inherit", True)
        require(type(inherit) is bool, "继承决定须为布尔值")
        t.update(inherit=inherit, notices={}, history=[])
        for field in ("type","difficulty","conditions"):
            t[field] = string(d.get(field,"未知"), 80)
        if "needs" in d:
            t["needs"]=dispatch.needs(d["needs"])
            require(all(isinstance(j["write"],str) for j in jobs),"资源名必须是字符串")
        portal.number(self.tasks,t,d)
        self.tasks[key] = t
        validate_graph(self.tasks)
        Workspace(self).configure(t,d)
        self.plan(t)
        self.audit.update(basis=t["basis"], plan=t["plan"]["mode"])
        return dict(task=key, state=t["state"])

    def plan(self,t):
        if t.get("needs"):
            saved=self.key
            self.key=t["id"]
            t["plan"]=dispatch.Scheduler(self).preview(t)
            self.key=saved
        else:
            t["plan"] = recommendation(self.s,t)
        t["mode"] = t["plan"]["mode"]
        queued=any(q["task"]==t["id"] and q["status"]=="排队" for q in self.s.get("queue",[]))
        t["state"] = "等待处理" if t["mode"]=="等待" or t.get("handoff") or queued else "待认领"

    def decision(self,t):
        while not t["current"] and t["parent"] and t.get("inherit", True):
            t = self.tasks[t["parent"]]
        return t["current"]

    def invalidate(self, before, key):
        # 版本替代先撤销受影响的执行权，再沿依赖和汇合边传播。
        affected = {i for i,t in self.tasks.items() if before[i] != self.decision(t)
                    and t["state"]!="已取消"}
        pending = list(affected)
        while pending:
            i = pending.pop()
            t = self.tasks[i]
            for k,other in self.tasks.items():
                if k in affected or other["state"]=="已取消":
                    continue
                if (i in other["depends"] and t["state"]=="已完成" or
                        k==t["parent"] and other["state"] in ("已完成","待审查","待验收")):
                    affected.add(k)
                    pending.append(k)
        for i in sorted(affected):
            t = self.tasks[i]
            roundtable.supersede(self.s, t, self.decision(t))
            prior = before[i]
            # 首次决定可直接用于尚无成果的活动任务。
            files = [f for f in self.s["files"] if f["task"]==i and f["decision"]==prior]
            if prior is None and not files and not t.get("writes") and not t["frozen"] and i==self.key and not t.get("needs"):
                continue
            if prior is None and not t["version"]:
                if t.get("needs"):
                    dispatch.revoke(self.s,t)
                continue
            for f in files:
                f.setdefault("obsolete",key)
            Workspace(self).obsolete(t,key)
            if t.get("needs"):
                dispatch.revoke(self.s,t)
                t.setdefault("old_checkpoints",[]).extend(t.pop("checkpoints",[]))
                t.pop("handoff",None)
                t.pop("team_digest",None)
            if t["version"]:
                t.setdefault("history",[]).append(dict(version=t["version"],decision=prior,
                    frozen=t["frozen"],submission=t.pop("submission",None),obsolete=key))
                t.update(epoch=t["epoch"]+1,holder=None,lease=0,frozen=None,
                         reason="决定或前置成果变化，须重新核验",progress="待复查")
            self.plan(t)
            t.setdefault("notices",{}).clear()
            for who in sorted(set(t["executors"]+[t["reviewer"]])):
                body = "依据变更，请补读并确认。"
                if self.decision(t)==key and who in self.tasks[self.key]["members"]:
                    body += key+" "+self.s["decisions"][-1]["body"]
                box=self.s["messages"]
                mid=len(box)+1
                box.append(dict(id=mid,task=i,sender=self.a,to=who,body=body,
                    thread=mid,reply=None,assignee=None,resolved=False,stage=0,at=time.time()))
                t["notices"][who]=mid

    def freeze(self,t):
        require(all(self.tasks[k]["state"]=="已完成" for k in t["depends"]),"前置成果已失效")
        children = [x for x in self.tasks.values() if x["parent"]==t["id"]]
        require(all(x["state"]=="已完成" for x in children),"必需子任务尚未验收")
        refs = []
        if "exchange_digest" in t:
            proof = digest(exchange.material(self.s,t))
            require(proof==t["exchange_digest"], "双身份冻结证据已变化")
            refs.append(proof)
        for child in children:
            require(self.freeze(child)==child["frozen"],"子任务版本已变化")
            refs.append(child["frozen"])
        inherited=set()
        if t.get("needs"):
            self.validate_checkpoint(t)
            inherited={ref["id"] for ref in self.checkpoint_files(t)}
            if "team_digest" in t:
                # 已冻结旧版本沿用原摘要格式，新提交绑定逐笔分工及有效交接链。
                current=digest(dispatch.review_material(self.s,t))
                require(t["team_digest"]==current,"分工成果已变化")
                refs.append(current)
        for f in self.s["files"]:
            if f["task"]==t["id"] and (f["id"] in inherited if t.get("needs") else f["version"]==t["version"]):
                require(artifact(self.root,f["path"])==f["sha256"],"成果摘要不符")
                require(not f.get("obsolete") and f["decision"]==self.decision(t),"成果依据的决定已失效")
                refs.append(f["sha256"])
        refs.extend(Workspace(self).evidence(t))
        return digest([t["id"], t["version"], self.decision(t), t["submission"], refs])

    def message(self, op, t, d):
        box, a = self.s["messages"], self.a
        if op=="post":
            to = d["to"]
            require(to in t["members"] and not self.s["members"][to].get("deleted"), "收件人未授权")
            parent = d.get("reply")
            seq = len(box)+1
            thread = seq
            if parent:
                original = self.find(box,parent)
                require(a in (original["to"],original["sender"],OWNER), "无权回复")
                thread = original["thread"]
            question = bool(d.get("question"))
            item = dict(id=seq,task=self.key,sender=a,to=to,body=string(d["body"]),
                        thread=thread,reply=parent,assignee=to if question else None,
                        resolved=False,stage=0,at=time.time())
            box.append(item)
            self.audit["private"] = to
            return dict(message=seq,thread=thread,stage=STAGES[0])
        m = self.find(box,d["id"])
        require(m["to"]==a, "仅收件人可回执")
        self.audit["private"] = m["sender"]
        if op=="resolve":
            require(m["assignee"]==a and m["stage"]>=2 and not m["resolved"],"须先处理问题")
            m["resolved"] = True
        else:
            require(m["stage"]+1==d["stage"]<=3, "不可跳过或重复回执")
            m["stage"] += 1
            if m["stage"]==3:
                if t.get("notices",{}).get(a)==m["id"]:
                    del t["notices"][a]
                upto = 0
                for row in box:
                    if row["to"]==a:
                        if row["stage"]<3:
                            break
                        upto = row["id"]
                self.s["cursor"][a] = upto
        return dict(message=m["id"],stage=STAGES[m["stage"]],resolved=m["resolved"])

    def find(self,items,key):
        row = next((i for i in items if i["id"]==key and i["task"]==self.key),None)
        require(row,"目标不在此任务")
        return row

    def check_limit(self,t,bound,skip=None):
        require(not self.s["paused"] and not t["paused"] and t["state"] not in (*END,"退回"),"任务已暂停、退回或结束")
        require(not any(x["status"]=="待核账" for x in self.s["calls"]),"存在待核账调用")
        used = [x for x in self.s["calls"] if x is not skip and x["status"] in ("已结算","在途","已发送")]
        def charge(x):
            return x["actual"] if x["status"]=="已结算" else x["bound"]
        floors = []
        if self.s["cap"] is not None:
            floors.append(self.s["cap"]-sum(charge(x) for x in used))
        if t["cap"] is not None:
            floors.append(t["cap"]-sum(charge(x) for x in used if x["task"]==self.key))
        require(floors, "未配置限额")
        require(min(floors)>0 and bound<=min(floors),"余额不足或达到限额")

    def finance(self,op,t,d):
        s = self.s
        if op in ("pause","limit"):
            self.owner()
            target = t or s
            name = "paused" if op=="pause" else "cap"
            value = d["value"]
            if op=="limit":
                amount(value)
            else:
                require(type(value) is bool,"暂停参数无效")
            self.audit["previous"] = target[name]
            target[name] = value
            return {name:value}
        require(self.internal,"不接受客户端直接入账")
        require(not t.get("needs"),"受管任务必须通过调度器预留")
        calls = s["calls"]
        if op=="reserve":
            require(not any(x["id"]==d["id"] for x in calls),"调用编号已用，禁止重发")
            row = dict(id=d["id"],task=self.key,bound=d.get("bound"),retry_of=d.get("retry_of"),
                       actor=self.a,model=s["members"][self.a]["model"],actual=None,status="在途",epoch=t["epoch"])
            if t["state"]=="执行中" and self.a in t["executors"] and "不同会话" in t["extra"]:
                row["requires_session"]=True
            try:
                if d.get("retry_of"):
                    prev = self.find(calls,d["retry_of"])
                    require(prev["actor"]==self.a and prev["status"] in ("已结算","拒绝"),"原请求未核清")
                bound = amount(row["bound"])
                require(not any(x["status"] in ("在途","已发送","待核账") for x in calls),"在途或待核账，禁止并发")
                self.check_limit(t,bound)
            except Refused as exc:
                row.update(status="拒绝",reason=str(exc))
            calls.append(row)
            return row.copy()
        row = self.find(calls,d["id"])
        require(row["actor"]==self.a,"调用身份不符")
        if op=="start":
            require(row["status"]=="在途","调用已开始或停派")
            try:
                self.check_limit(t,row["bound"],skip=row)
                row["status"]="已发送"
            except Refused as exc:
                row.update(status="拒绝",reason=str(exc))
        else:
            if row["status"]=="已结算":
                require(type(d.get("actual")) is int and row["actual"]==d["actual"],"重复结算内容不同")
                return row.copy()
            require(row["status"]=="已发送","调用状态不符")
            cost = d["actual"]
            output=d.get("output")
            if isinstance(output,str) and 0<len(output.strip())<=4000:
                row["pending_output"]=output.strip()
            needs_result=t["state"]=="执行中" and row.get("epoch")==t["epoch"]
            if (needs_result or row.get("requires_session")) and self.a in t["executors"] and review.session_key(d.get("execution_session")):
                row["execution_session"]=d["execution_session"]
                review.contribute(t,self.a,row["execution_session"],row.get("model"),"provider")
            if row.get("requires_session") and not row.get("execution_session"):
                row.update(status="待核账", reason="缺少回执执行会话")
            elif type(cost) is not int or not 0<=cost<=row["bound"] or (needs_result and not row.get("pending_output")):
                row["status"]="待核账"
            else:
                row.update(status="已结算",actual=cost,usage=d["usage"])
                if row.get("pending_output"):
                    row["output"]=row.pop("pending_output")
        return row.copy()
    def run(self,op,d):
        s,a = self.s,self.a
        if op in bindings.ACTIONS:
            return bindings.manage(self,op,d)
        if op in exchange.ACTIONS:
            return exchange.run(self,op,d)
        if op in portal.HOST_ACTIONS:
            return portal.manage(self,op,d)
        if op=="configure_library":
            require(portal.permitted(self,"knowledge"),"缺少知识整理授权")
            return knowledge.configure(self,d)
        if op=="configure":
            self.owner()
            return dispatch.catalog(s,d)
        if op=="create":
            return self.create(d)
        self.key = d.get("task")
        t = self.tasks.get(self.key)
        if op in ("limit","pause") and self.key is None:
            return self.finance(op,None,d)
        require(t and a in t["members"],"任务不存在或无权访问")
        if t.get("remote") and not self.internal:
            require(op not in ("reopen","claim","submit","file","progress","block","stage","merge"),
                    "请由节点中心回收执行权")
        if (t.get("needs") and a!=t["holder"] and a!=OWNER and op in ("submit","checkpoint","file")):
            # 队友只写本人分工。最终冻结、交接和全局检查点仍由当代唯一持有人负责。
            require(t["state"]=="执行中" and not (s["paused"] or t["paused"]) and t["lease"]>time.time()
                    and type(d.get("epoch")) is int and t["epoch"]==d["epoch"],"分工执行权已失效")
            rows=[c for c in s["calls"] if c["task"]==self.key and c.get("epoch")==t["epoch"]
                  and c["actor"]==a and c["session"]==self.session and c.get("output")
                  and c["status"]=="已结算" and c["decision"]==self.decision(t)
                  and d.get("call",c["id"])==c["id"]]
            require(len(rows)==1,"缺少有效分工回执")
            row=rows[0]
            changes=row.setdefault("contribution",{})
            if op=="submit":
                require("submission" not in changes,"分工已交付")
                changes["submission"]=string(d["body"])
            elif op=="checkpoint":
                changes["checkpoint"]=dict(progress=string(d["progress"]),next=string(d["next"]),
                                           failed=dispatch.tags(d.get("failed",[])))
            else:
                require(d["path"] in [j["write"] for j in t["jobs"] if j["job"] in row["jobs"]],
                        "仅可登记本人分工的写入路径")
                return self.register_file(t,d)
            return dict(task=self.key,call=row["id"],jobs=row["jobs"],state=t["state"])
        if op in dispatch.CONTROL:
            if op not in ("reconcile","release","finish","expire","handoff","ack_result","defer_result"):
                require(not (s["paused"] or t["paused"] or t["state"] in END),"已暂停或结束")
            return dispatch.Scheduler(self).run(t,op,d)
        state = t["state"]
        if op in FINANCE_ACTIONS:
            return self.finance(op,t,d)
        if op in ("post","receipt","resolve"):
            return self.message(op,t,d)
        if op=="index_memory":
            require(portal.permitted(self,"knowledge"),"缺少知识整理授权")
            return knowledge.organize(self,t,d)
        if op in ("withdraw","correct","expire_memory"):
            return knowledge.change(self,t,op,d)
        require(state not in END, "任务已终止")
        require(op in ("cancel","block") or (op=="reopen" and self.internal and a==OWNER)
                or not (s["paused"] or t["paused"]), "已暂停")
        if op in ("claim","review","accept"):
            require(a not in t.get("notices",{}),"请先逐级确认最新变更通知")
        if op in Workspace.actions:
            return Workspace(self).run(op,t,d)
        if op in roundtable.ACTIONS:
            return roundtable.run(self,t,op,d)
        if op=="propose":
            row = dict(task=self.key,id=len(s["proposals"])+1,by=a,body=string(d["body"]),status="提案")
            s["proposals"].append(row)
            return dict(proposal=row["id"])
        if op in ("approve","reject"):
            require(state not in ("待审查","待验收"),"版本已冻结")
            sig = self.signer(t,"decider")
            p = self.find(s["proposals"],d["proposal"])
            require(p["status"]=="提案","该提案已经裁决")
            if p.get("meeting"):
                require(p["base"]==self.decision(t), "会议依据已过期")
            p.update(status="通过" if op=="approve" else "驳回",signature=sig)
            if op=="approve":
                before={i:self.decision(x) for i,x in self.tasks.items()}
                key = f"D{len(s['decisions'])+1:03}"
                version = 1+sum(x["task"]==self.key for x in s["decisions"])
                row = dict(task=self.key,id=key,version=version,proposal=p["id"],body=p["body"],
                           replaces=t["current"],signer=sig)
                s["decisions"].append(row)
                t["current"] = key
                self.invalidate(before,key)
                knowledge.publish(s,t,"决定",key,p["body"],sig)
            return dict(proposal=p["id"],status=p["status"],decision=t["current"])
        if op=="override":
            self.owner()
            require(state=="待认领" and any(c["mode"]==d["mode"] and
                all(r in ("历时较长","同耗时优先低成本和少人") for r in c["reasons"])
                for c in t["plan"]["candidates"]), "不可选择不合规方案")
            self.audit.update(previous=t["mode"],reason=string(d["reason"]))
            t["mode"] = t["manual_mode"] = d["mode"]
            return dict(mode=t["mode"])
        if op=="claim":
            require(not t.get("needs"),"受管任务须由调度器分配")
            require(state=="待认领" and a in t["executors"],"不可认领")
            require(not t["independent"] or a!=t["reviewer"],"不得复核自己的成果")
            require(all(self.tasks[k]["state"]=="已完成" for k in t["depends"]),"前置未完成")
            check_member(s,t["reviewer"])
            check_member(s,t["decider"])
            t.update(state="执行中",holder=a,epoch=t["epoch"]+1,lease=time.time()+86400,
                     version=t["version"]+1,reason="",progress="已认领")
            review.contribute(t,a,self.session,s["members"][a]["model"],"claim")
        elif op=="cancel":
            self.owner()
            t.update(state="已取消",epoch=t["epoch"]+1,holder=None,lease=0,reason=string(d["reason"]))
        elif op=="reopen":
            self.owner()
            require(self.key not in s.get("exchanges",{}),"双身份退回后请使用修改并重交")
            require(not t.get("needs") or state!="执行中","请通过接力撤销执行权")
            require(state in ("退回","已阻塞","等待处理","执行中"),"当前状态不可重排")
            self.audit["reason"]=string(d["reason"])
            t.update(epoch=t["epoch"]+1,holder=None,lease=0,frozen=None,state="待评估")
            self.plan(t)
        elif op in ("block","submit","file","progress"):
            self.active(t,d)
            if op=="file":
                return self.register_file(t,d)
            if op=="progress":
                t["progress"]=string(d["body"])
            elif op=="block":
                t.update(state="已阻塞",reason=string(d["reason"]),holder=None,epoch=t["epoch"]+1,lease=0)
            else:
                require(not any(c["task"]==self.key and c["status"] in dispatch.OPEN for c in s["calls"]),
                        "未决调用不能提交")
                batch=[c for c in s["calls"] if c["task"]==self.key and c.get("epoch")==t["epoch"]]
                if t.get("needs"):
                    require(batch,"缺少分工回执")
                    t["team_digest"]=digest(dispatch.review_material(s,t))
                else:
                    # 被预检拒绝的旧调用从未发送。纯手工任务仍可提交。
                    batch=[c for c in batch if c["status"]!="拒绝"]
                require(all(dispatch.successful(c) for c in batch),"分工结果不完整，禁止提交")
                t["submission"]=string(d["body"])
                if self.key in s.get("exchanges",{}):
                    require(self.internal, "双身份成果须由原执行回执交付")
                    t["exchange_digest"]=digest(exchange.material(s,t))
                t["frozen"]=self.freeze(t)
                t.update(state="待审查",lease=0,holder=None,progress="已冻结")
                self.audit["frozen"]=t["frozen"]
        elif op in ("review","accept","return"):
            require(state in ("待审查","待验收") and t["frozen"]==d.get("frozen"),"未冻结或版本不符")
            sig = self.signer(t,"reviewer")
            if self.key in s.get("exchanges",{}):
                require(t.get("exchange_digest"), "历史演练缺少完整证据，请重新派发")
                if op=="accept":
                    require(sig["kind"]=="人" and not self.internal and "trace" not in d,
                            "双身份成果必须由人最终验收")
            def contributors(item):
                return item["contributors"]+[v for child in self.tasks.values()
                    if child["parent"]==item["id"] for v in contributors(child)]
            people = contributors(t)
            if t["independent"]:
                review.independent(people,sig,t["extra"])
            if "trace" in d:
                sig["trace"]=d["trace"]
                self.audit["trace"]=d["trace"]
            sig.update(action=op,independent=t["independent"],basis=t["basis"],contributors=people,
                       reason=string(d["reason"]),frozen=t["frozen"])
            if op=="return":
                t.update(state="退回",reason=sig["reason"])
            else:
                require(self.freeze(t)==t["frozen"],"版本已变更")
                require(state==("待审查" if op=="review" else "待验收"),"请先审查再验收")
                require(not any(m["task"]==self.key and m["assignee"] and not m["resolved"]
                                for m in s["messages"]),"有未解决问题")
                t["state"]="待验收" if op=="review" else "已完成"
                if op=="accept":
                    knowledge.publish(s,t,"成果",t["frozen"],t["submission"],sig)
            t["signatures"].append(sig)
            self.audit["frozen"] = t["frozen"]
        else:
            raise Refused("未知操作")
        if t["state"]!="执行中":
            if t.get("needs"):
                dispatch.revoke(s,t)
            Workspace(self).release(t)
        return dict(task=self.key,state=t["state"],epoch=t["epoch"],version=t["version"],frozen=t["frozen"])

    def register_file(self,t,d):
        if t.get("needs"):
            assigned={j["job"] for j in t["jobs"] if j["write"]==d["path"]}
            require(not any(c["task"]==t["id"] and c.get("epoch")==t["epoch"] and c["actor"]!=self.a
                            and assigned.intersection(c.get("jobs",[])) for c in self.s["calls"]),
                    "写入路径已分配给其他成员")
        sha=artifact(self.root,d["path"])
        require(not any(f.get("obsolete") and f["task"]==self.key and f["sha256"]==sha
                        for f in self.s["files"]), "失效成果不能直接沿用")
        require(not any(f["path"]==d["path"] for f in self.checkpoint_files(t)), "已登记此路径")
        row=dict(task=self.key,id=len(self.s["files"])+1,path=d["path"],sha256=sha,
                 author=self.a,version=t["version"],decision=self.decision(t),
                 scope=self.key,source=string(d.get("source","执行者提交")))
        self.s["files"].append(row)
        return row
