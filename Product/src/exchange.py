"""一次交换的取件、结算和应用回执是三个独立事务。远程 I/O 不持数据库锁。"""
import time
import uuid

import bindings
import dispatch
import review
from integration import require

ACTIONS = {"exchange_create", "exchange_take", "exchange_finish", "exchange_apply", "exchange_wait"}
STEPS = ("提问", "答复", "交付")


def material(state, t):
    """按原始回执重建当前版本的证据，排除会变化的在线状态和当前授权。"""
    x = state["exchanges"][t["id"]]
    calls = [c for c in state["calls"] if c["task"]==t["id"] and c["epoch"]==t["epoch"]]
    messages = [m for m in state["messages"] if m["task"]==t["id"] and m["id"] in x["messages"]]
    require(len(calls)==3 and len(messages)==2 and [c["id"] for c in calls]==x["calls"]
            and [c["actor"] for c in calls]==[x["a"],x["b"],x["a"]]
            and all(dispatch.successful(c) and c["thread"]==x["thread"] for c in calls)
            and all(m["stage"]==3 and m["call"]==c["id"] and m["body"]==c["output"]
                    for m,c in zip(messages,calls))
            and messages[-1]["reply"]==messages[0]["id"] and t["submission"]==calls[-1]["output"],
            "双身份回执、消息或交付内容发生变化")
    decision = next((d for d in state["decisions"] if d["id"] == calls[-1]["decision"]),None)
    return dict(calls=calls,messages=messages,decision=decision,inputs=x["inputs"],epochs=x["epochs"])


def operation(cmd, actor, session):
    op = type(cmd)(cmd.s, cmd.root, actor, session, True)
    op.key = cmd.key
    return op


def create(cmd, d):
    from board import string, amount
    s = cmd.s
    a, b = d["a"], d["b"]
    require(a != b and not s["paused"] and type(d["simulated"]) is bool, "请选择不同身份并确认项目未暂停")
    parties = [a, b]
    epochs = {}
    for who in parties:
        entry = bindings.verified(s, who)
        require({"input","thread"} <= set(entry["scope"]), "需要本人输入及定向线程授权")
        require(entry["epoch"] == d["epochs"][who], "授权已变化，请刷新后重新确认")
        require(entry["spec"]["simulated"] == d["simulated"], "请分开执行离线预演和真实调用")
        epochs[who] = entry["epoch"]
    require(1 <= amount(d["rounds"]) <= 3 and 1 <= amount(d["seconds"]) <= 86400,
            "允许 1～3 步，截止时间须在一天内")
    cap = amount(d["budget"])
    inputs = {a:string(d["inputA"]), b:string(d["inputB"])}
    if d.get("retry"):
        task = cmd.key = d["retry"]
        t = cmd.tasks[task]
        prev = s["exchanges"][task]
        require(t["state"]=="退回" and t["frozen"] and t["frozen"]==d.get("frozen")
                and t["epoch"]==d["epoch"] and not t["paused"], "请刷新后选择已退回的冻结版本")
        require((a,b)==(prev["a"],prev["b"]) and prev["simulated"]==d["simulated"]
                and t["title"]==d["title"] and t["cap"]==cap, "重交须沿用原任务、身份和总预算")
        require(cmd.freeze(t)==t["frozen"],"退回版本证据已变化")
        t["history"].append(dict(version=t["version"],epoch=t["epoch"],frozen=t["frozen"],
                                 submission=t.pop("submission"),decision=t["current"],reason=t["reason"],
                                 thread=prev["thread"],calls=prev["calls"],proof=t.pop("exchange_digest")))
        t.update(state="待认领",frozen=None)
    else:
        task = cmd.create(dict(title=d["title"], criteria="核对同一线程的提问、答复和交付",
                               executors=parties, independent=True))["task"]
    t = cmd.tasks[task]
    t["cap"] = cap
    session = uuid.uuid4().hex
    operation(cmd, a, session).run("claim", dict(task=task))
    s.setdefault("exchanges", {})[task] = dict(
        a=a, b=b, epochs=epochs, epoch=t["epoch"], inputs=inputs, simulated=d["simulated"],
        expires=time.time()+d["seconds"], rounds=d["rounds"], step=0, messages=[],
        pending=None, calls=[], status="待派发", session=session)
    return dict(task=task, epoch=t["epoch"])


def check(cmd, t, x):
    require(t["epoch"] == x["epoch"] and t["state"] == "执行中", "任务代次已失效")
    require(not (cmd.s["paused"] or t["paused"]), "已暂停，保留进度")
    require(min(x["expires"], t["lease"]) > time.time(), "已到截止时间")
    require(x["step"] < x["rounds"], "已到步数上限")
    for actor, epoch in x["epochs"].items():
        require(bindings.verified(cmd.s, actor)["epoch"] == epoch, "授权已替换，禁止转派")


def take(cmd, t, x, d):
    s = cmd.s
    who = x["b"] if x["step"] == 1 else x["a"]
    entry = s["bindings"][who]
    spec = entry["spec"]
    require(not x["pending"] and x["step"] == d["step"] and who == d["actor"]
            and d["driver"] == spec["driver"], "该步骤已领取或驱动方不匹配")
    check(cmd, t, x)
    require(spec == d["spec"], "宿主档案变化，请重新检查")
    decision = cmd.decision(t)
    require(not decision or "decision" in entry["scope"], "当前决定未获读取授权")
    bound = spec["bound"]
    if t["cap"] == 0:
        require(bound == 0 and not any(c["status"]=="待核账" for c in s["calls"]),
                "仅允许零费用且无待核账的调用")
        if s["cap"] is not None:
            cmd.check_limit(dict(t, cap=None), bound)
    else:
        cmd.check_limit(t, bound)
    dispatch.Scheduler(cmd).check_capacity(spec["group"], spec["policy"], bound)
    cid = uuid.uuid4().hex
    session = uuid.uuid4().hex
    if x["messages"]:
        mid = x["messages"][-1]
        op = operation(cmd, who, session)
        for stage in (1, 2):
            op.message("receipt", t, dict(id=mid, stage=stage))
    row = dict(id=cid, task=t["id"], project=s["id"], actor=who, session=session,
               model=s["members"][who]["model"], epoch=t["epoch"], decision=decision,
               adapter=spec["kind"], route=spec["name"], version=spec["version"], driver=spec["driver"],
               proof=entry["proof"], group=spec["group"], simulated=spec["simulated"],
               destination=spec["destination"],scope=entry["scope"],estimate=bound,
               step=x["step"], status="已发送", actual=None, bound=bound, sent=time.time(),
               incoming=x["messages"][-1] if x["messages"] else None)
    s["calls"].append(row)
    x["calls"].append(cid)
    x.update(pending=cid, status="已领取，等待回执")
    return dict(id=cid, session=session, actor=who)


def finish(cmd, t, x, d):
    row = cmd.find(cmd.s["calls"], d["id"])
    require(x["pending"] == row["id"] and row["status"] == "已发送"
            and row["session"] == d["session"] and row["actor"] == d["actor"]
            and row["epoch"] == d["epoch"] and row["route"] == d["route"]
            and row["model"] == d["model"] and row["version"] == d["version"]
            and row["driver"] == d["driver"], "回执与当前调用不匹配")
    op = operation(cmd, row["actor"], row["session"])
    op.finance("settle", t, d)
    row.update(d.get("metadata",{}))
    row["received"]=time.time()
    if row["status"] == "待核账":
        row["reason"] = d.get("failure") or "用量或结果未知"
        binding=cmd.s["bindings"].get(row["actor"])
        if d.get("reauthorize") and binding and binding.get("proof")==row["proof"]:
            binding.pop("proof",None)
            binding["diagnostic"]=row["reason"]
        x["status"] = row["reason"] + "，待核账"
    else:
        x["status"] = "已结算，待处理"
    return dict(id=row["id"], status=row["status"])


def advance(cmd, t, x):
    row = cmd.find(cmd.s["calls"], x["pending"])
    require(dispatch.successful(row), "原调用尚未核清，禁止重发")
    check(cmd, t, x)
    require(row["decision"] == cmd.decision(t), "决定已变化，回复不可沿用")
    actor = row["actor"]
    op = operation(cmd, actor, row["session"])
    parent = row["incoming"]
    if parent:
        op.message("receipt", t, dict(id=parent, stage=3))
        if x["step"] == 1:
            op.message("resolve", t, dict(id=parent))
    review.contribute(t, actor, row.get("execution_session") or row["session"], row["model"], "provider")
    result = dict(task=t["id"], call=row["id"])
    if x["step"] < 2:
        target = x["a"] if parent else x["b"]
        post = op.message("post", t, dict(to=target, reply=parent, body=row["output"], question=not parent))
        x["messages"].append(post["message"])
        x["thread"] = post["thread"]
        row["outgoing"] = post["message"]
        cmd.s["messages"][-1]["call"] = row["id"]
        result.update(post)
        x["status"] = "待派发" if x["step"]+1 < x["rounds"] else "已到步数上限"
    else:
        row["thread"] = x["thread"]
        result.update(op.run("submit", dict(task=t["id"], epoch=x["epoch"], body=row["output"])))
        x["status"] = "已交付，待审查"
    row["thread"] = x["thread"]
    x.update(pending=None, step=x["step"]+1)
    return result


def run(cmd, action, data):
    cmd.owner()
    cmd.audit["private"] = "owner"
    if action == "exchange_create":
        return create(cmd, data)
    cmd.key = data["task"]
    t = cmd.tasks[cmd.key]
    x = cmd.s["exchanges"][cmd.key]
    if action == "exchange_wait":
        if x["step"] == data["step"] and x["pending"] == data["pending"]:
            x["status"] = data["reason"]
        return dict(status=x["status"])
    if action == "exchange_finish":
        return finish(cmd, t, x, data)
    if action == "exchange_apply":
        require(x["pending"] == data["id"], "该回执不在当前步骤")
        return advance(cmd, t, x)
    return take(cmd, t, x, data)
