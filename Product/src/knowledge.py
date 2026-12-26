"""读时按项目和任务构造有效索引。只允许从签署来源摘录，不允许改写事实。"""
import time
from integration import Refused, require


def publish(state, t, kind, source, text, signer):
    rows = state["knowledge"]
    rows.append(dict(id=len(rows)+1, task=t["id"], scope=t["id"], kind=kind, source=source,
                     version=t["version"] if kind == "成果" else state["decisions"][-1]["version"],
                     body=text[:500], revision=1, signer=signer["id"], at=signer["at"]))


def validity(cmd, t, row, now):
    if row.get("status"):
        return row["status"]
    if row.get("expires", 1e20) <= now:
        return "已过期"
    if row.get("kind", "决定") == "决定":
        return "有效" if row["source"] == t["current"] else "已替换"
    if t["state"] != "已完成" or t["frozen"] != row["source"]:
        return "已失效"
    try:
        if cmd.freeze(t) == row["source"]:
            return "有效"
    except (Refused, OSError):
        pass
    return "来源不符"


def select(cmd, allowed, history=False, query=""):
    now = time.time()
    for row in cmd.s["knowledge"]:
        if row["task"] not in allowed:
            continue
        t = cmd.tasks[row["task"]]
        if history and cmd.a not in ("owner", t["reviewer"], t["decider"]):
            continue
        status = validity(cmd, t, row, now)
        if (history or status == "有效") and query.casefold() in row["body"].casefold():
            yield dict(row, kind=row.get("kind", "决定"), status=status)


def change(cmd, t, op, d):
    from board import string
    row = cmd.find(cmd.s["knowledge"], d["id"])
    kind = row.get("kind", "决定")
    sig = cmd.signer(t, "reviewer" if kind == "成果" else "decider")
    now = time.time()
    require(validity(cmd, t, row, now) == "有效", "知识版本已失效")
    reason = string(d["reason"])
    if op == "withdraw":
        row["status"] = "已撤回"
    elif op == "expire_memory":
        until = d["expires"]
        require(type(until) is int and 0 < until <= 253402300799, "过期时间须为 Unix 秒")
        row["expires"] = until
    else:
        text = string(d["body"], 500)
        source = t["submission"] if kind == "成果" else cmd.find(cmd.s["decisions"], row["source"])["body"]
        require(text in source, "纠错须摘录签署原文，修改依据请重新裁决")
        new = dict(row, id=len(cmd.s["knowledge"])+1, revision=row.get("revision", 1)+1,
                   body=text, replaces=row["id"], at=now, signer=sig["id"])
        new.pop("changes", None)
        cmd.s["knowledge"].append(new)
        row["status"] = "已纠错"
        cmd.audit["replacement"] = new["id"]
    row.setdefault("changes", []).append(dict(action=op, reason=reason, signer=sig, expires=row.get("expires")))
    return dict(memory=row["id"], status=validity(cmd, t, row, now))
