"""受信调度程序。所有分配与核账操作均在 Board 的写事务中执行。"""
import time
import uuid
from collections import Counter

from integration import Refused, require
import review

OPEN = ("在途", "已发送", "待核账")
PRIVATE = {"configure", "allocate", "dispatch", "finish", "release", "reconcile", "expire",
           "relay", "take_result", "ack_result", "defer_result"}
CONTROL = PRIVATE | {"enqueue", "handoff", "checkpoint"}
CAPABILITIES = ("skills", "tools", "data")


def offline(state,who):
    # 按需启动的适配器不需要常驻。已开始心跳的会话则必须仍在线。
    last=state["heartbeats"].get(who)
    return who!="owner" and last is not None and time.time()-last>=35


def text(value):
    require(isinstance(value,str) and 0 < len(value.strip()) <= 4000, "缺少有效文本")
    return value.strip()


def tags(values):
    require(isinstance(values,list), "应提供标签列表")
    return sorted({text(v) for v in values})


def money(value):
    require(type(value) is int and 0 <= value <= 10**12, "费用未知或超出范围")
    return value


def reconcile(row,d):
    require(row["status"] in ("已发送","待核账"),"无需核账")
    require(d["outcome"] in ("成功","失败","未执行","已完成"),"外部结果尚未核清")
    charge=money(d["actual"])
    require(charge<=money(row["bound"]),"核账金额超过预留上界，需另行核查")
    require(d["outcome"]!="未执行" or charge==0,"未执行的调用不能扣费")
    if d["outcome"] in ("成功","已完成") and row.get("pending_output"):
        require("output" not in d or text(d["output"])==row["pending_output"],"结果与原回执不一致")
        row["output"]=row["pending_output"]
    if d["outcome"] in ("成功","已完成"):
        require("output" in d or row.get("output"),"核清成功须提供原回执输出")
        if "execution_session" in d:
            require(review.session_key(d["execution_session"]) and
                    row.get("execution_session",d["execution_session"])==d["execution_session"],
                    "执行会话为空或与回执不符")
            row["execution_session"]=d["execution_session"]
    row.pop("pending_output",None)
    row.update(status="已结算",actual=charge,evidence=text(d["evidence"]),
               outcome=d["outcome"],reason="已按凭证核账",closed=time.time())
    if "output" in d:
        require(d["outcome"] in ("成功","已完成"),"不能释放失败结果")
        row["output"]=text(d["output"])


def catalog(state, data):
    """整体替换配置，不合并旧授权。凭据别名与适配器绑定，不接受凭据内容。"""
    require(not any(c["status"] in OPEN for c in state["calls"]), "先核清占用")
    require(not any(t["state"]=="执行中" and (t.get("needs") or t["holder"] in data["actors"])
                    for t in state["tasks"].values()),
            "请先交接运行中的任务")
    cfg = {key:{} for key in ("roles","models","groups","adapters","actors")}
    for key,g in data["groups"].items():
        require(type(g["slots"]) is int and 1<=g["slots"]<=128, "共享槽数无效")
        cfg["groups"][text(key)] = dict(slots=g["slots"],cap=money(g["cap"]),
                                        max_calls=money(g.get("max_calls",10**12)))
    for kind in ("adapters","roles","models"):
        for key,item in data[kind].items():
            entry = {field:tags(item[field]) for field in CAPABILITIES}
            if kind=="adapters":
                require(item["group"] in cfg["groups"] and item["level"] in ("L0","L1","L2"),
                        "共享组或接入能力无效")
                entry.update(group=item["group"],kind=text(item["kind"]),version=text(item["version"]),
                             level=item["level"])
            if kind=="models":
                require(item["adapter"] in cfg["adapters"], "未登记适配器")
                entry.update(adapter=item["adapter"],bound=money(item["bound"]),estimate=money(item["estimate"]))
                require(entry["estimate"]<=entry["bound"], "估算高于上界")
            cfg[kind][text(key)] = entry
    old=state.get("catalog",{}).get("actors",{})
    for who,binding in data["actors"].items():
        require(who not in state.get("hosts", {}), "受信宿主身份不能由调度档案接管")
        person=state["members"].get(who)
        require(person and person["kind"]=="Agent" and not person.get("deleted"), "执行身份未注册")
        role,model=binding["role"],binding["model"]
        require(role in cfg["roles"] and model in cfg["models"], "岗位或型号未登记")
        if who in old:
            require(old[who]["role"]==role, "换模型不可改变身份职责")
        choice=cfg["models"][model]
        adapter=cfg["adapters"][choice["adapter"]]
        grant=binding["grant"]
        require(grant["model"]==model and grant["adapter"]==choice["adapter"], "授权与接入不匹配")
        limits=(cfg["roles"][role],choice,adapter)
        effective={k:sorted(set(tags(grant[k])).intersection(*(v[k] for v in limits)))
                   for k in CAPABILITIES}
        require(type(binding["ready"]) is int and binding["ready"]>=0, "可用时间无效")
        # 宿主按项目、身份、型号和适配器四元组解析凭据，从不复用旧模型的凭据。
        cfg["actors"][who]=dict(role=role,model=model,rights=effective,ready=binding["ready"],
                               grant=text(grant["basis"]))
        person.update(model=model,adapter=choice["adapter"])
    require(set(old)<=set(cfg["actors"]), "撤销身份请清空授权，不能移除既有授权边界")
    state["catalog"]=cfg
    for q in state.get("queue",[]):
        if q["status"]=="排队":
            q.update(status="已撤销",reason="授权已变更，需重新入队")
    state["generation"]=state.get("generation",0)+1
    return dict(generation=state["generation"])


def needs(data):
    fields={k:tags(data[k]) for k in CAPABILITIES}
    require(fields["data"], "必须明确数据范围")
    return fields


def permitted(state, t, actor):
    if actor=="owner" or not t.get("needs"):
        return True
    person=state["members"][actor]
    profile=state.get("catalog",{}).get("actors",{}).get(actor)
    return person["kind"]=="人" or bool(profile and
        set(t["needs"]["data"])<=set(profile["rights"]["data"]))


def successful(c):
    return (c["status"]=="已结算" and c.get("outcome","成功") in ("成功","已完成")
            and isinstance(c.get("output"),str) and bool(c["output"].strip()))


def shared_result(c):
    """白名单投影，不传会话、计费、凭据或原始使用记录。"""
    item={k:c[k] for k in ("id","actor","jobs","status","outcome") if k in c}
    if successful(c):
        item["output"]=c["output"]
        item.update({k:v for k,v in c.get("contribution",{}).items() if k in ("submission","checkpoint")})
    return item


def review_material(state,t):
    """分工与检查点只取当前决定的有效链。签署者不需要调用账本或重试记录。"""
    points=t.get("checkpoints",[])
    epochs={t["epoch"],*(p["epoch"] for p in points)}
    results=[shared_result(c) for c in state["calls"] if c["task"]==t["id"] and c.get("ticket")
             and c["epoch"] in epochs]
    for row in results:
        if "checkpoint" in row:
            row["checkpoint"]={k:row["checkpoint"][k] for k in ("progress","next")}
    checkpoints=[{k:p[k] for k in ("epoch","holder","version","decision","progress","next","files")}
                 for p in points]
    return dict(team_results=results,checkpoints=checkpoints)


def visible(state, actor, allowed):
    """私有的队列、报价及待选接班人不进入一般成员快照。"""
    if actor!="owner":
        state.pop("catalog",None)
        state.pop("queue",None)
        for t in state["tasks"].values():
            t.pop("handoff",None)
            t.pop("old_checkpoints",None)
            t.pop("session",None)
            if t.get("needs"):
                for person in t["contributors"]:
                    person.pop("session",None)
            if (t.get("needs") and t["id"] in allowed and actor in (t["reviewer"],t["decider"])
                    and t["frozen"] and t["state"] in ("待审查","待验收","已完成")):
                t.update(review_material(state,t))
            elif actor!=t["holder"] or t["lease"]<=time.time():
                t.pop("checkpoints",None)
            elif t.get("needs"):
                rows=[c for c in state["calls"] if c["task"]==t["id"] and c.get("ticket")]
                t["team_results"]=[shared_result(c) for c in rows if c["epoch"]==t["epoch"]
                                   and c["status"]=="已结算" and c.get("output")]
                if t.get("checkpoints"):
                    point=t["checkpoints"][-1]
                    point["resolved"]=[shared_result(c) for c in rows
                                       if c["id"] in point["pending"] and c["status"] not in OPEN]
                    t["checkpoints"]=[point]
    else:
        state["queue"]=[q for q in state.get("queue",[]) if q["task"] in allowed]
        for key in allowed:
            t=state["tasks"][key]
            if t.get("needs") and t["frozen"]:
                t["team_results"]=review_material(state,t)["team_results"]


def revoke(state,t):
    """未发送的预留可退回。已发动作须先查证，绝不重发。"""
    for c in state["calls"]:
        if c["task"]!=t["id"] or not c.get("ticket"):
            continue
        if c["status"]=="在途":
            c.update(status="已核销",actual=0,reason="执行权已回收")
        elif c["status"]=="已发送":
            c.update(status="待核账",reason="已发动作结果未知")
        if c.get("delivery") in ("pending","delivering"):
            # 撤权后只保留结果供接班人读取，不能再按旧会话调用回调。
            c.update(delivery="closed",retry_at=0)
            c.pop("receipt",None)
    for q in state.get("queue",[]):
        if q["task"]==t["id"] and q["status"] in ("排队","已分配"):
            q["status"]="已撤销"
    t.pop("session",None)


class Scheduler:
    def __init__(self,op):
        self.op=op
        self.s=op.s
        self.cfg=self.s.get("catalog",{})
        self.queue=self.s.setdefault("queue",[])
        self.calls=self.s["calls"]
        self.peers=op.peer_calls

    def eligibility(self,t,who,level):
        person=self.s["members"][who]
        b=self.cfg.get("actors",{}).get(who)
        if not b:
            return "缺少能力档案"
        model=self.cfg["models"][b["model"]]
        adapter=self.cfg["adapters"][model["adapter"]]
        if not person["available"] or not person["authorized"] or not person["grant"] or person["until"]<=time.time():
            return "授权过期或身份不可用"
        if b["ready"]>time.time() or person["ready"] is None or person["ready"]>0:
            return "尚未空闲"
        if offline(self.s,who):
            return "成员心跳超时"
        if who in t.get("notices",{}):
            return "尚未确认决定"
        if t["independent"] and (who==t["reviewer"] or
                ("不同型号" in t["extra"] and self.s["members"][t["reviewer"]]["model"] in (None,b["model"]))):
            return "独立性不足"
        if adapter["level"] < level:
            return "接入级别不足"
        for key in CAPABILITIES:
            if not set(t["needs"][key])<=set(b["rights"][key]):
                return "缺少授权或能力 "+key
        return None

    def check_group(self,group,amount,skip=None,count=1,slots=None):
        policy=self.cfg["groups"][group]
        self.check_capacity(group,policy,amount,skip,count,slots)

    def check_capacity(self,group,policy,amount,skip=None,count=1,slots=None):
        rows=[r for r in self.calls+self.peers if r is not skip and r.get("group")==group]
        require(not any(r["status"]=="待核账" for r in rows), "共享额度待核账")
        require(sum(r["status"] in (*OPEN,"已结算") for r in rows)+count<=policy["max_calls"], "调用次数已耗尽")
        # 票据在每个组只预留峰值槽数。不同项目即使票号相同也有独立的预留编号。
        active={}
        for row in rows+([skip] if skip is not None else []):
            if row["status"] in OPEN:
                active[row.get("slot",row["id"])]=row.get("peak",1)
        extra=0 if skip is not None else (count if slots is None else slots)
        require(sum(active.values())+extra<=policy["slots"], "共享槽已满")
        used=sum(r["bound"] if r["status"] in OPEN else r["actual"] if r["status"]=="已结算" else 0
                 for r in rows)
        require(used<policy["cap"] and used+amount<=policy["cap"], "共享额度耗尽")

    def check_signers(self,t):
        reviewer=t["reviewer"]
        if t["independent"]:
            def contributors(task):
                yield from task["contributors"]
                for child in self.s["tasks"].values():
                    if child["parent"]==task["id"]:
                        yield from contributors(child)
            model=self.s["members"][reviewer]["model"]
            for person in contributors(t):
                require(person["id"]!=reviewer, "无独立复核者")
                if "不同型号" in t["extra"]:
                    require(model and person["model"] and model!=person["model"],"复核型号与历史贡献冲突")
        for who in (t["decider"],reviewer):
            require(permitted(self.s,t,who),"签署人无数据授权")
            person=self.s["members"][who]
            require(not offline(self.s,who) and person["available"] and person["authorized"] and person["grant"] and
                    (person["until"] is None or person["until"]>time.time()),"签署人不可用")

    def candidates(self,t,level,installed):
        busy={r["actor"] for r in self.calls if r["status"] in OPEN}
        busy.update(x["holder"] for x in self.s["tasks"].values()
                    if x["state"]=="执行中" and x["lease"]>time.time())
        result=[]
        for who in t["executors"]:
            reason=self.eligibility(t,who,level)
            previous=t.get("handoff",{})
            if not reason and who==previous.get("previous") and self.cfg["actors"][who]["model"]==previous.get("model"):
                reason="旧执行者已撤权"
            if not reason and who in busy:
                reason="人员已占用"
            row=dict(actor=who,reason=reason)
            if not reason:
                binding=self.cfg["actors"][who]
                model=self.cfg["models"][binding["model"]]
                adapter=self.cfg["adapters"][model["adapter"]]
                if installed is not None and [model["adapter"],binding["model"]] not in installed:
                    row["reason"]="未安装适配器"
                row.update(model=binding["model"],adapter=model["adapter"],level=level,capability=adapter["level"],
                           group=adapter["group"],estimate=model["estimate"],bound=model["bound"])
            result.append(row)
        return sorted(result,key=lambda x:(bool(x["reason"]),x.get("bound",0),x.get("estimate",0)))

    def reassess_active(self,t):
        """保留分配时的方案与执行权。只更新当前能否继续派发的建议。"""
        ticket=next((q for q in self.queue if q["task"]==t["id"] and q.get("epoch")==t["epoch"]),None)
        if not ticket or not ticket.get("plan"):
            return
        plan=dict(ticket["plan"])
        try:
            require(not ticket.get("draining"),"分工失败，等待其余回执和回调")
            require(not self.s["paused"] and not t["paused"],"任务已暂停")
            self.check_signers(t)
            for row in self.calls:
                if row["id"] not in ticket["calls"]:
                    continue
                reason=self.eligibility(t,row["actor"],ticket["level"])
                require(not reason,reason)
                require(row["status"]!="待核账","待核账")
                if row["status"]=="在途":
                    self.op.check_limit(t,row["bound"],skip=row)
                    self.check_group(row["group"],row["bound"],skip=row)
        except Refused as exc:
            plan.update(mode="等待",missing=[str(exc)],minutes=None,lead=None)
        t["plan"]=plan

    def preview(self,t):
        """建议与实际预留共用筛选，不在读取建议时创建调用。"""
        ticket=next((q for q in self.queue if q["task"]==t["id"] and q["status"]=="排队"),{})
        level=ticket.get("level","L1")
        options=self.candidates(t,level,None)
        missing=[]
        try:
            self.check_signers(t)
            if self.op.root is not None:
                self.op.validate_checkpoint(t)
            require(not any(self.op.tasks[k]["state"]!="已完成" for k in t["depends"]),"等待前置任务")
            require(not t["parent"] or not self.op.tasks[t["parent"]]["paused"],"父任务暂停")
            require(not any(c["status"] in OPEN and not c.get("ticket") for c in self.calls),"旧调用需先核清")
            locked={k for c in self.calls if c["status"] in OPEN for k in c.get("resources",[])}
            require(not any(j["write"] in locked for j in t["jobs"]),"写入资源已被预约")
        except Refused as exc:
            missing.append(str(exc))
        selected=[] if missing else self.select(t,options)
        while True:
            plan=self.op.recommend(t,[c["actor"] for c in selected])
            if plan["mode"]=="等待":
                if not selected:
                    missing.extend(row["reason"] for row in options if row["reason"])
                if not missing:
                    missing.extend(reason for c in plan["candidates"] for reason in c["reasons"])
                break
            try:
                self.batches(t,selected,plan)
                break
            except Refused as exc:
                selected.pop()["reason"]=str(exc)
        plan["missing"]=list(dict.fromkeys(missing))
        plan["snapshot"]["trigger"]=level if ticket else "尚未入队，按最低自动级别 L1 估算"
        return plan

    def enqueue(self,t,d):
        self.op.owner()
        ticket=text(d["ticket"])
        require(len(ticket)<=96,"事件编号过长")
        level=d.get("level","L2")
        require(level in ("L1","L2"),"L0 只能人工查询")
        known=next((q for q in self.queue if q["ticket"]==ticket),None)
        if known:
            require(known["task"]==t["id"] and known["level"]==level,"事件编号已被占用")
            return dict(ticket=ticket,status=known["status"])
        require(t["state"] in ("待认领","等待处理") and not any(
            q["task"]==t["id"] and q["status"]=="排队" for q in self.queue),"已有执行者或待处理事件")
        self.queue.append(dict(task=t["id"],ticket=ticket,level=level,status="排队",
                               decision=self.op.decision(t),at=time.time(),generation=self.s["generation"]))
        return dict(ticket=ticket,status="排队")

    def select(self,t,options):
        selected=[]
        sequential=any(j["after"] for j in t["jobs"]) or len({j["write"] for j in t["jobs"]})<len(t["jobs"])
        for candidate in options:
            if candidate["reason"]:
                continue
            try:
                total=sum(x["bound"] for x in selected)+candidate["bound"]
                self.op.check_limit(t,total)
                group=candidate["group"]
                same=[x for x in selected if x["group"]==group]
                # 有前后关系时，先确认至少一槽可用，实际并发由分工后的拓扑决定。
                self.check_group(group,sum(x["bound"] for x in same)+candidate["bound"],
                                 count=len(same)+1,slots=1 if sequential else None)
            except Refused as error:
                candidate["reason"]=str(error)
                continue
            selected.append(candidate)
        if t.get("manual_mode") in ("单人","执行加复核") or t.get("checkpoints"):
            return selected[:1]
        return selected

    @staticmethod
    def peaks(batches):
        widths=Counter((member["group"],rank) for rank,member,_ in batches)
        peaks={}
        for (group,_),width in widths.items():
            peaks[group]=max(peaks.get(group,0),width)
        return peaks

    def batches(self,t,selected,plan):
        chosen=next(c for c in plan["candidates"] if c["mode"]==plan["mode"])
        owners={job:who for job,who,_,_ in chosen["jobs"]}
        # 跨身份依赖拆成后续调用。相同写区及同一身份的调用保持顺序。
        members={x["actor"]:x for x in selected if x["actor"] in owners.values()}
        ranks,by_write,by_actor,groups={},{},{},{}
        for job in t["jobs"]:
            key=job["job"]
            who=owners[key]
            prior=set(job["after"])
            if job["write"] in by_write:
                prior.add(by_write[job["write"]])
            rank=max([by_actor.get(who,0)]+[ranks[p]+int(owners[p]!=who) for p in prior])
            ranks[key]=by_actor[who]=rank
            by_write[job["write"]]=key
            groups.setdefault((rank,who),[]).append(key)
        batches=[(r,members[who],jobs) for (r,who),jobs in sorted(groups.items(),key=lambda x:x[0][0])]
        self.op.check_limit(t,sum(m["bound"] for _,m,_ in batches))
        for g,peak in self.peaks(batches).items():
            rows=[m for _,m,_ in batches if m["group"]==g]
            self.check_group(g,sum(m["bound"] for m in rows),count=len(rows),slots=peak)
        return chosen,batches

    @staticmethod
    def predecessors(t,batches):
        # 依赖只取显式 after 和同写区的前次写入。同一身份的批次只约束顺序，不转发无关正文。
        call_for={job:i for i,(_,_,jobs) in enumerate(batches) for job in jobs}
        ids=[uuid.uuid4().hex for _ in batches]
        inputs=[set() for _ in batches]
        writes={}
        for job in t["jobs"]:
            index=call_for[job["job"]]
            inputs[index].update(call_for[key] for key in job["after"])
            if job["write"] in writes:
                inputs[index].add(writes[job["write"]])
            inputs[index].discard(index)
            writes[job["write"]]=index
        previous={}
        for i,(_,member,_) in enumerate(batches):
            actor=member["actor"]
            requires=[ids[j] for j in sorted(inputs[i])]
            after=previous.get(actor)
            yield ids[i],requires,([after] if after and after not in requires else [])
            previous[actor]=ids[i]

    def allocate(self,t,d):
        q=next((q for q in self.queue if q["ticket"]==d["ticket"] and q["task"]==t["id"]),None)
        require(q and q["status"]=="排队","无待派事件")
        require(t["state"] in ("待认领","等待处理"),"任务已认领或终止")
        def wait(reason):
            q.update(reason=reason)
            t.update(state="等待处理",reason=reason)
            return dict(ticket=q["ticket"],status="排队",reason=reason)
        if q["generation"]!=self.s["generation"] or q["decision"]!=self.op.decision(t):
            q["status"]="已撤销"
            return dict(ticket=q["ticket"],status="已撤销",reason="授权或决定已变更，需重新入队")
        if any(self.op.tasks[k]["state"]!="已完成" for k in t["depends"]):
            return wait("等待前置任务")
        if t["parent"] and (self.op.tasks[t["parent"]]["paused"] or
                            self.op.tasks[t["parent"]]["state"] in ("已取消","已完成")):
            return wait("父任务已暂停或结束")
        options=q["candidates"]=self.candidates(t,q["level"],d.get("installed"))
        try:
            self.check_signers(t)
            self.op.validate_checkpoint(t)
        except Refused as exc:
            return wait(str(exc))
        possible=[r for r in options if not r["reason"]]
        if not possible:
            return wait("无合规执行者")
        if any(c["status"] in OPEN and not c.get("ticket") for c in self.calls):
            return wait("旧调用需先核清")
        taken={key for c in self.calls if c["status"] in OPEN for key in c.get("resources",[])}
        resources={job["write"] for job in t["jobs"]}
        if resources & taken:
            return wait("写入资源已被预约")
        selected=self.select(t,options)
        if not selected:
            return wait(possible[0]["reason"])
        while selected:
            plan=q["plan"]=self.op.recommend(t,[x["actor"] for x in selected])
            if plan["mode"]=="等待":
                return wait("M07 无可行方案，检查期限、预算与签署人")
            try:
                chosen,batches=self.batches(t,selected,plan)
                break
            except Refused as exc:
                if len(selected)==1:
                    return wait(str(exc))
                selected.pop()["reason"]="依赖分批预留不足，缩减并发"
        leader=plan["lead"]
        t.update(state="执行中",mode=plan["mode"],plan=plan,holder=leader,epoch=t["epoch"]+1,
                 lease=time.time()+86400,version=t["version"]+1,reason="",progress="已分配")
        q.update(status="已分配",epoch=t["epoch"],mode=t["mode"],jobs=chosen["jobs"],reason="",calls=[])
        sessions={}
        peaks=self.peaks(batches)
        reservations={group:uuid.uuid4().hex for group in peaks}
        for (rank,member,jobs),(cid,requires,serial) in zip(batches,self.predecessors(t,batches)):
            who=member["actor"]
            if who not in sessions:
                sessions[who]=uuid.uuid4().hex
                review.contribute(t,who,sessions[who],member["model"],"allocate")
            session=sessions[who]
            if who==leader:
                t["session"]=session
            row=dict(member,task=t["id"],ticket=q["ticket"],id=cid,session=session,decision=q["decision"],
                     epoch=t["epoch"],status="在途",actual=None,resources=sorted(resources),
                     jobs=jobs,slot=reservations[member["group"]],peak=peaks[member["group"]],
                     rank=rank,requires=requires,serial=serial,created=time.time())
            self.calls.append(row)
            q["calls"].append(cid)
        t.pop("handoff",None)
        return dict(ticket=q["ticket"],status="已分配",calls=q["calls"],epoch=t["epoch"],leader=leader)

    def result_delivery(self,t,c,action,d):
        """领取的是本地回调，绝不改变模型派发状态。"""
        require(c["epoch"]==t["epoch"] and t["state"]=="执行中" and t["lease"]>time.time(),
                "回调代次失效")
        require(c["status"]=="已结算" and c.get("output"),"尚无可交付结果")
        if action=="take_result":
            require(c.get("delivery") in ("pending","delivering") and
                    c.get("retry_at",0)<=time.time(),"已领取或暂缓")
            c.update(delivery="delivering",receipt=uuid.uuid4().hex,retry_at=time.time()+300)
            return c.copy()
        require(c.get("delivery")=="delivering" and c["receipt"]==d["receipt"],"回调已失效")
        c.update(delivery="done" if action=="ack_result" else "pending",
                 retry_at=0 if action=="ack_result" else time.time()+2)
        c.pop("receipt")
        return dict(id=c["id"],delivery=c["delivery"])

    def update_batch(self,t,q):
        """失败只停止新派发，等已发动作及成功结果的本地交付结束再撤权。"""
        if q["status"]!="已分配" or t["epoch"]!=q["epoch"]:
            return
        batch=[x for x in self.calls if x.get("ticket")==q["ticket"]]
        if any(x["status"] not in OPEN and not successful(x) for x in batch):
            q.update(draining=True,reason="分工失败，等待其余回执和回调")
            for other in batch:
                if other["status"]=="在途":
                    other.update(status="已核销",actual=0,reason="同批分工未完成")
        if any(x["status"] in OPEN for x in batch):
            return
        if not q.get("draining"):
            q["status"]="已处理"
            return
        if any(x.get("delivery") in ("pending","delivering") for x in batch):
            return
        reason="分工失败或未执行，需核查后重排"
        q.update(status="需检查",reason=reason,draining=False)
        self.handoff(t,dict(epoch=t["epoch"],reason=reason))
        if all(x["status"] in ("已核销","拒绝") for x in batch):
            t.pop("handoff",None)

    def process_call(self,t,action,d):
        c=self.op.find(self.calls,d["id"])
        require(c.get("ticket"),"非调度调用")
        q=next(q for q in self.queue if q["ticket"]==c["ticket"])
        if action in ("take_result","ack_result","defer_result"):
            result=self.result_delivery(t,c,action,d)
            if action=="ack_result":
                self.update_batch(t,q)
            return result
        if action=="dispatch":
            require(c["status"]=="在途","已发或已核销，禁止重放")
            c.setdefault("capability",c["level"])
            c["level"]=q["level"]
            done={p["id"] for p in self.calls if p.get("ticket")==c["ticket"] and successful(p)}
            require(set(c.get("requires",[])+c.get("serial",[]))<=done,"前置分工未结算")
            # 不同层可重叠。临时满槽只等待，不能核销或突破预留。
            if "peak" in c:
                busy=sum(p.get("slot")==c["slot"] and p["status"]=="已发送" for p in self.calls)
                require(busy<c["peak"],"等待同票共享槽")
            try:
                require(t["state"]=="执行中" and c["epoch"]==t["epoch"] and t["lease"]>time.time(),
                        "执行权过期")
                require(not t["parent"] or not self.op.tasks[t["parent"]]["paused"],"父任务暂停")
                require(c["decision"]==self.op.decision(t),"决定已变更")
                self.check_signers(t)
                why=self.eligibility(t,c["actor"],c["level"])
                require(not why,why)
                self.op.check_limit(t,c["bound"],skip=c)
                self.check_group(c["group"],c["bound"],skip=c)
                self.op.validate_checkpoint(t)
            except Refused as exc:
                c.update(status="拒绝",reason=str(exc),actual=0)
            else:
                c.update(status="已发送",sent=time.time())
        elif action=="release":
            require(c["status"]=="在途","只能核销未发送预留")
            c.update(status="已核销",reason=text(d["reason"]),actual=0)
        elif action=="reconcile":
            reconcile(c,d)
            if c.get("output") and "不同会话" in t["extra"]:
                require(c.get("execution_session"),"须核对模型回执中的执行会话")
        else:
            if c["status"]=="已结算":
                require(type(d.get("actual")) is int and c["actual"]==d["actual"]
                        and c.get("output")==d.get("output"),"重复结算内容不同")
                return c.copy()
            require(c["status"]=="已发送","调用状态不符")
            actual=d.get("actual")
            output=d.get("output")
            if review.session_key(d.get("execution_session")):
                c["execution_session"]=d["execution_session"]
            if "不同会话" in t["extra"] and not c.get("execution_session"):
                c.update(status="待核账",reason="缺少回执执行会话")
                if isinstance(output,str) and 0<len(output.strip())<=4000:
                    c["pending_output"]=output.strip()
            elif (type(actual) is not int or not 0<=actual<=c["bound"] or
                    not isinstance(output,str) or not 0<len(output.strip())<=4000):
                c.update(status="待核账",reason="费用或外部结果未知")
                if isinstance(output,str) and 0<len(output.strip())<=4000:
                    c["pending_output"]=output.strip()
            else:
                c.update(status="已结算",actual=actual,usage=d.get("usage"),closed=time.time(),output=output)
        if c["status"]=="已结算" and c.get("output"):
            if c.get("execution_session"):
                review.contribute(t,c["actor"],c["execution_session"],c["model"],"provider")
            c.update(delivery="pending" if t["state"]=="执行中" and c["epoch"]==t["epoch"] else "closed")
        self.update_batch(t,q)
        return c.copy()

    def checkpoint(self,t,d):
        self.op.active(t,d)
        require(t.get("needs"),"仅适用于受管调度任务")
        entry=dict(epoch=t["epoch"],holder=t["holder"],decision=self.op.decision(t),
                   version=t["version"],at=time.time(),progress=text(d["progress"]),
                   failed=tags(d.get("failed",[])),next=text(d["next"]),
                   files=self.op.checkpoint_files(t),
                   pending=[x["id"] for x in self.calls if x["task"]==t["id"] and x["status"] in OPEN])
        t.setdefault("checkpoints",[]).append(entry)
        self.op.validate_checkpoint(t)
        return dict(epoch=t["epoch"],index=len(t["checkpoints"]))

    def handoff(self,t,d,expired=False):
        self.op.owner()
        require(t["state"]=="执行中" and type(d.get("epoch")) is int and t["epoch"]==d["epoch"],
                "旧代次不能改派")
        if expired:
            require(t["lease"]<=time.time(),"执行权尚未过期")
        reason=text(d["reason"])
        if not t.get("checkpoints") or t["checkpoints"][-1]["epoch"]!=t["epoch"]:
            # 会话突然退出时仅保留已入库事实，不推断外部动作成功。
            t.setdefault("checkpoints",[]).append(dict(epoch=t["epoch"],holder=t["holder"],
                decision=self.op.decision(t),version=t["version"],at=time.time(),progress=t["progress"],
                failed=[reason],next="核对最近进度与未决动作",files=self.op.checkpoint_files(t),pending=[
                    x["id"] for x in self.calls if x["task"]==t["id"] and x["status"] in OPEN]))
        point=t["checkpoints"][-1]
        point["files"]=self.op.checkpoint_files(t)
        chain={p["epoch"] for p in t["checkpoints"]}
        point["results"]=[shared_result(c) for c in self.calls if c["task"]==t["id"]
                          and c.get("epoch") in chain and c["status"]=="已结算" and c.get("output")]
        point["pending"]=sorted({cid for p in t["checkpoints"] for cid in p["pending"]} | {x["id"] for x in self.calls
                                if x["task"]==t["id"] and x["status"] in OPEN})
        revoke(self.s,t)
        self.op.release_workspace(t)
        t["handoff"]=dict(previous=t["holder"],model=self.s["members"][t["holder"]]["model"],reason=reason)
        t.update(state="等待处理",holder=None,epoch=t["epoch"]+1,lease=0,reason=reason,progress="等待接力")
        return dict(task=t["id"],state=t["state"],epoch=t["epoch"])

    def run(self,t,action,d):
        if action=="reconcile" and not t.get("needs"):
            self.op.owner()
            row=self.op.find(self.calls,d["id"])
            require(row["task"]==t["id"],"请核对调用所属任务")
            if t["id"] in self.s.get("exchanges",{}):
                require(set(d)=={"task","id","actual","evidence","outcome"},
                        "双身份核账只能确认原回执")
            reconcile(row,d)
            if row.get("requires_session") and row.get("output"):
                require(row.get("execution_session"),"须核对模型回执中的执行会话")
            if row.get("execution_session") and row["actor"] in t["executors"]:
                review.contribute(t,row["actor"],row["execution_session"],row.get("model"),"provider")
            if (row["outcome"] in ("失败","未执行") and t["state"]=="执行中"
                    and row.get("epoch")==t["epoch"]):
                t.update(state="等待处理",holder=None,lease=0,epoch=t["epoch"]+1,reason="调用未完成")
                t.pop("session",None)
                self.op.release_workspace(t)
            return row.copy()
        require(t.get("needs") and self.cfg,"未配置能力档案或任务需求")
        if action=="checkpoint":
            return self.checkpoint(t,d)
        self.op.owner()
        if action=="relay":
            c=self.op.find(self.calls,d["id"])
            require(all(successful(x) for x in self.calls if x.get("ticket")==c["ticket"]),
                    "分工结果不完整，禁止自动接力")
            require(c.get("ticket") and c["actor"]==t["holder"] and c["session"]==t.get("session")
                    and c["epoch"]==t["epoch"]==d["epoch"] and c["session"]==d["session"]
                    and c["status"]=="已结算" and c.get("output") and c["output"]==d["output"],"原回执无效")
            require(not any(x["task"]==t["id"] and x["status"] in OPEN for x in self.calls),
                    "本任务尚未核清")
            require(not any(q["ticket"]==text(d["ticket"]) for q in self.queue),"接力须使用新票号")
            why=self.eligibility(t,c["actor"],c["level"])
            require(not why,why)
            # 操作对象仍为 owner，检查点按原执行会话验证。三步共用同一写事务。
            author=type(self.op)(self.s,self.op.root,c["actor"],c["session"],True)
            author.key=t["id"]
            Scheduler(author).checkpoint(t,d)
            self.handoff(t,d)
            origin=next(q for q in self.queue if q["ticket"]==c["ticket"])
            return self.enqueue(t,dict(ticket=d["ticket"],level=origin["level"]))
        if action in ("handoff","expire"):
            return self.handoff(t,d,action=="expire")
        if action=="enqueue":
            return self.enqueue(t,d)
        if action=="allocate":
            return self.allocate(t,d)
        return self.process_call(t,action,d)
