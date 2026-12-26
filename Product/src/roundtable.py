"""限轮圆桌。预算按发言席次计，外部调用另受 M06 的金额上限约束。"""
import time
from integration import require
from dispatch import permitted

ACTIONS = {"convene", "opinion", "challenge", "minutes"}


def status(m, now):
    if m.get("stop"):
        return "已停止"
    if now >= m["deadline"]:
        m["stop"] = "超时"
        return "已停止"
    return "公开质询" if m["round"] else "独立提交"


def audience(t, m):
    return {"owner", t["decider"], t["reviewer"], *m["participants"]}


def project(t, actor, now):
    meetings = t.get("meetings", [])
    t["meetings"] = [m for m in meetings if actor in audience(t, m)]
    for m in t["meetings"]:
        m["phase"] = status(m, now)
        if not m["round"]:
            m["entries"] = [e for e in m["entries"] if e["by"] == actor]


def run(cmd, t, action, data):
    from board import string, check_member
    now = time.time()
    who, state = cmd.a, cmd.s
    meetings = t.setdefault("meetings", [])
    require(t["state"] not in ("待审查", "待验收"), "任务已冻结")
    if action == "convene":
        require(who in ("owner", t["decider"]), "无召集权限")
        require(not meetings or status(meetings[-1], now) == "已停止", "已有会议进行中")
        require(not meetings or not meetings[-1]["round"] or "minutes" in meetings[-1]
                or meetings[-1]["decision"] != cmd.decision(t), "请先整理上一场的纪要")
        people = data["participants"]
        require(isinstance(people, list) and 2 <= len(people) == len(set(people))
                and set(people) <= set(t["members"]), "参会范围无效")
        for person in [*people, t["decider"]]:
            check_member(state, person)
            require(permitted(state, t, person), "参会数据未授权")
        require(not t["independent"] or t["reviewer"] not in people, "独立复核者不得参与制作")
        for field, limit in (("rounds", 50), ("seconds", 2592000), ("budget", 100000)):
            require(type(data[field]) is int and 0 < data[field] <= limit, "会议限制无效")
        m = dict(id=len(meetings)+1, participants=list(people), topic=string(data["topic"], 240),
                 decider=t["decider"], deadline=now+data["seconds"], rounds=data["rounds"],
                 budget=data["budget"], entries=[], round=0, decision=cmd.decision(t))
        meetings.append(m)
    else:
        require(meetings and meetings[-1]["id"] == data["meeting"], "会议已更替")
        m = meetings[-1]
        phase = status(m, now)
        require(cmd.decision(t) == m["decision"], "会议依据已变更")
        if action == "minutes":
            sig = cmd.signer(t, "decider")
            require(phase == "已停止" and m["round"] and "minutes" not in m, "尚未公开、仍在讨论或已有纪要")
            items = data["pending"]
            require(isinstance(items, list), "待决清单格式错误")
            for item in items:
                require(item["owner"] in audience(t, m) and permitted(state, t, item["owner"]),
                        "待决项缺少合法处理人")
                check_member(state, item["owner"])
            notes = {k: string(data[k]) for k in ("consensus", "dispute", "basis")}
            notes["pending"] = [dict(body=string(i["body"]), owner=i["owner"]) for i in items]
            notes.update(signer=sig, candidates=[])
            for e in m["entries"]:
                if e["round"] == 0:
                    key = len(state["proposals"])+1
                    state["proposals"].append(dict(task=t["id"], id=key, by=e["by"], body=e["body"],
                                                   status="提案", meeting=m["id"], base=m["decision"]))
                    notes["candidates"].append(key)
            m["minutes"] = notes
        else:
            require(who in m["participants"], "未获参会授权")
            require(phase == ("独立提交" if action == "opinion" else "公开质询"), "会议阶段不符")
            current = m["round"]
            require(current == data["round"], "轮次已变更")
            speakers = {e["by"] for e in m["entries"] if e["round"] == current}
            require(who not in speakers, "本轮已发言")
            m["entries"].append(dict(by=who, round=current, body=string(data["body"]),
                                     basis=string(data["basis"]), at=now))
            if len(speakers)+1 == len(m["participants"]):
                if current == m["rounds"]:
                    m["stop"] = "轮次已满"
                else:
                    m["round"] += 1
            if len(m["entries"]) == m["budget"]:
                m.setdefault("stop", "预算用尽")
    return dict(meeting=m["id"], phase=status(m, now), round=m["round"], stop=m.get("stop"))


def supersede(state, task, decision):
    for m in task.get("meetings", []):
        if m["decision"] != decision:
            m.setdefault("stop", "依据变更")
            m["superseded"] = True
    for p in state["proposals"]:
        if p["task"] == task["id"] and p.get("meeting") and p["status"] == "提案":
            p["status"] = "未采纳"
