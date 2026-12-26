"""签署前收集实际写入会话。旧库只从已提交事件取证。"""
import json
import re
import uuid

from integration import require

WRITES = {"submit", "checkpoint", "file", "progress", "stage", "merge", "opinion", "challenge"}
VERDICTS = {"审查通过":"review", "验收通过":"accept", "退回":"return"}


def session_key(value):
    if not isinstance(value, str) or not value.strip() or len(value)>256:
        return None
    value = value.strip()
    if value.casefold() in ("local", "scheduler", "unknown", "未知"):
        return None
    try:
        return uuid.UUID(value).hex
    except ValueError:
        return value


def contribute(t, who, session, model, source):
    person = dict(id=who, session=session, model=model, source=source)
    if person not in t["contributors"]:
        t["contributors"].append(person)


def recover(c, s, task):
    """旧版 contributors 只有认领者。历史证据不全时禁止仅凭认领记录通过。"""
    for row in s["calls"]:
        if row["task"]==task["id"] and row.get("ticket") and row.get("output"):
            require(session_key(row.get("execution_session")), "缺少模型回执的执行会话")
            contribute(task,row["actor"],row["execution_session"],row["model"],"provider")
    if not task.get("tracked_sessions"):
        submitted = False
        # 旧版只写入过 claim / allocate，原记录保留，标明其来源。
        for p in task["contributors"]:
            p.setdefault("source","allocate" if task.get("needs") else "claim")
        for event in c.execute("SELECT actor,action,detail FROM events WHERE pid=? AND task=? ORDER BY seq",
                               (s["id"],task["id"])):
            action = event["action"]
            if action not in WRITES:
                continue
            detail = json.loads(event["detail"])
            who = event["actor"]
            contribute(task,who,detail.get("session"),s["members"][who]["model"],action)
            if action=="submit" and detail["result"].get("frozen")==task["frozen"]:
                submitted = True
        require(submitted, "缺少历史提交会话证据")
    for child in s["tasks"].values():
        if child["parent"] == task["id"]:
            recover(c,s,child)


def independent(people, sig, extra):
    require(all(p["id"]!=sig["id"] for p in people),"执行者不得独立签署")
    if "不同型号" in extra:
        require(sig["model"] and all(p["model"] and p["model"]!=sig["model"] for p in people),
                "不满足复核加严规则")
    if "不同会话" in extra:
        signer = session_key(sig["session"])
        require(signer,"缺少复核会话")
        for person in people:
            actual = session_key(person.get("session"))
            require(actual != signer and (actual or person.get("source")=="claim"),
                    "贡献会话缺失或与复核会话相同")


def verdict(reply):
    """只接收独立的结论标签。正文中的自然语言不能触发通过。"""
    require(isinstance(reply,str), "复核回执须为文本")
    match = re.fullmatch(r"(审查通过|验收通过|退回)(?:[：:]\s*(.+))?", reply.strip(), re.S)
    require(match, "请返回审查通过、验收通过或退回，并在冒号后填写理由")
    label, reason = match.groups()
    require(reason or label=="退回", "通过意见须包含依据")
    return VERDICTS[label], reply.strip() if reason else "退回：未提供理由"
