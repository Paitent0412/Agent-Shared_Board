"""本机成员入口。身份授权持久化，入口凭据只留在签发服务内存。"""
import re
import time

import dispatch
import review
from integration import require

HOST_ACTIONS = {"host_save", "host_issue", "host_revoke", "member_delete"}
RIGHTS = {"create", "knowledge"}


def generation(state, actor):
    base = state.get("generation", 0)
    host = state.get("hosts", {}).get(actor)
    return (base, host["epoch"]) if host else base


def manage(cmd, action, data, *, binding=False):
    from board import check_member, member, string
    cmd.owner()
    s = cmd.s
    hosts = s.setdefault("hosts", {})
    actor = string(data["actor"], 64)
    require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", actor) and
            actor.casefold() not in {"owner","constructor","prototype","tostring","valueof"},
            "请使用英文开头的身份编号，不可使用保留名称")
    old = hosts.get(actor)
    require(not s["members"].get(actor, {}).get("deleted"), "身份已删除，历史编号不可复用")
    if action == "member_delete":
        require(old and old["epoch"] == data.get("epoch"), "仅能删除当前版本的本机登记成员")
        require(not any(c["actor"] == actor and c["status"] in dispatch.OPEN for c in s["calls"]),
                "该成员有未结调用，请先核账")
        require(not any(t["state"] not in ("已完成","已取消") and
                        actor in (t["holder"],t["reviewer"],t["decider"],*t["executors"])
                        for t in cmd.tasks.values()), "该成员仍有未结束任务，请先交接或结束任务")
        require(not any(m.get("assignee")==actor and not m["resolved"] and
                        cmd.tasks[m["task"]]["state"]!="已取消" for m in s["messages"]),
                "请先解决交给该成员的问题")
        s["members"][actor].update(deleted=True,authorized=False,available=False,grant="已删除")
        s.get("bindings",{}).pop(actor,None)
        s["heartbeats"].pop(actor,None)
        hosts.pop(actor)
        cmd.audit.update(private="owner",target=actor)
        return dict(actor=actor,deleted=True)
    require(binding or actor not in s.get("bindings", {}), "请从运行配置管理该身份，不能签发第二入口")
    if action == "host_save":
        require((old is None and actor not in s["members"] and data.get("epoch") is None)
                or (old and data.get("epoch") == old["epoch"]), "身份已占用或登记已变化")
        model = string(data["model"], 100)
        adapter = string(data["adapter"], 100)
        seconds = data["seconds"]
        require(type(seconds) is int and 1 <= seconds <= 31536000, "授权有效期须在一年内")
        rights = data.get("rights", [])
        require(isinstance(rights, list) and set(rights) <= RIGHTS, "未知维护权限")
        brief = string(data["brief"], 1000) if rights else ""
        if old:
            m = s["members"][actor]
            require(m["model"] == model and m["adapter"] == adapter, "更换型号或接入方式请新建身份")
        require(actor not in s.get("catalog", {}).get("actors", {}), "受调度身份请由原宿主管理")
        s["members"][actor] = member("Agent", string(data["grant"], 240), model, adapter, time.time()+seconds)
        hosts[actor] = dict(epoch=old["epoch"] if old else 0, rights=sorted(set(rights)), brief=brief)
    else:
        require(old and data.get("epoch") == old["epoch"], "请刷新后选择已登记的宿主身份")
        if action == "host_revoke":
            s["members"][actor]["authorized"] = False
        else:
            require(cmd.internal and review.session_key(data["session"]), "请使用专用签发入口及实际会话")
            check_member(s, actor)
            old["issued"] = time.time()
            old["session"] = string(data["session"], 128)
            old["generation"] = s.get("generation",0)
    host = hosts[actor]
    host["epoch"] += 1
    s["heartbeats"].pop(actor, None)
    if action != "host_issue":
        host.pop("issued", None)
        host.pop("session", None)
        host.pop("generation", None)
    cmd.audit.update(private="owner", target=actor, rights=host["rights"],
                     until=s["members"][actor]["until"], grant=s["members"][actor]["grant"])
    return dict(actor=actor, epoch=host["epoch"], generation=s.get("generation", 0))


def project(state, actor):
    hosts = state.pop("hosts", {})
    state["maintenance"] = hosts.get(actor, {}).get("rights", [])
    state["instruction"] = hosts.get(actor, {}).get("brief", "")
    now = time.time()
    beats = state.pop("heartbeats")
    state["online"] = []
    for who, m in state["members"].items():
        m["active"] = bool(m["authorized"] and m["available"] and
                           (m["until"] is None or m["until"] > now))
        if m["active"] and now - beats.get(who, 0) < 35:
            state["online"].append(who)
        if actor == "owner":
            m["seen"] = beats.get(who)
            if who in hosts:
                m["host"] = hosts[who]
                if m["host"].get("generation")!=state.get("generation",0):
                    m["host"].pop("issued",None)
                    m["host"].pop("session",None)
        elif actor != who:
            m.pop("grant", None)


def permitted(cmd, right):
    return cmd.a == "owner" or right in cmd.s.get("hosts", {}).get(cmd.a, {}).get("rights", [])


def creation(cmd, data):
    """维护授权不能修改他人权限、签署者、预算或向外部调度。"""
    from board import check_member
    if cmd.a == "owner":
        return data
    require(permitted(cmd, "create") and not cmd.s["paused"], "未授权建卡或项目暂停")
    require(set(data) <= {"title","criteria","executors","parent","phase"}, "维护入口仅可建普通任务或阶段卡")
    executors = data.get("executors", ["owner"])
    require(isinstance(executors,list) and len(executors)==1, "请指定一名执行者")
    check_member(cmd.s, executors[0])
    if data.get("parent"):
        parent = cmd.tasks.get(data["parent"])
        require(parent and parent.get("phase") and cmd.a in parent["members"]
                and not parent["paused"] and dispatch.permitted(cmd.s,parent,cmd.a),
                "仅可在本人可见且未暂停的阶段内建卡")
    return dict(data, executors=executors, watchers=[cmd.a], decider="owner", reviewer="owner")


def number(tasks, task, data):
    parent = tasks.get(task["parent"])
    if data.get("phase"):
        require(data["phase"] is True and not parent, "阶段卡必须在项目顶层")
        task["phase"] = True
        task["code"] = f"P{sum(bool(t.get('phase')) for t in tasks.values()):02d}"
    elif parent and parent.get("phase"):
        index = 1 + sum(t["parent"] == parent["id"] for t in tasks.values())
        task["code"] = f"{parent['code']}-T{index}"
