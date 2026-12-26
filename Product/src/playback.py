"""事件内保存变化的任务投影。回放只折叠已提交的事实，不调用命令处理器。"""
import json
import roundtable


def frames(cmd):
    s = cmd.s
    result = {}
    for key, t in cmd.tasks.items():
        result[key] = dict(state=t["state"], decision=cmd.decision(t), version=t["version"], epoch=t["epoch"],
                           frozen=t["frozen"], paused=t["paused"] or s["paused"],
                           reason=t["reason"], holder=t["holder"], type=t.get("type"),
                           difficulty=t.get("difficulty"), resources=t.get("conditions"),
                           slots=t["slots"], shared=t["shared"],
                           models=sorted({p["model"] or "未知" for p in t["contributors"]}),
                           ledger={})
    for c in s["calls"]:
        result[c["task"]]["ledger"][c["id"]] = dict(status=c["status"], actual=c.get("actual"),epoch=c.get("epoch"),
            model=c.get("model") or s["members"][c["actor"]]["model"], outcome=c.get("outcome"))
    return result


def record(cmd, before, action, data, result):
    changes = {}
    for key, frame in frames(cmd).items():
        prev = before.get(key)
        if key != cmd.key and frame == prev:
            continue
        old = prev["ledger"] if prev else {}
        frame["ledger"] = {k:v for k,v in frame["ledger"].items() if old.get(k) != v}
        changes[key] = frame
    entry = dict(changes=changes, human=not cmd.internal and cmd.s["members"][cmd.a]["kind"] == "人")
    if action in roundtable.ACTIONS:
        m = cmd.tasks[cmd.key]["meetings"][-1]
        entry.update(result, topic=m["topic"])
        if action == "opinion" and m["round"]:
            entry["published"] = m["entries"]
        if action == "challenge":
            entry["challenge"] = m["entries"][-1]
        if action == "minutes":
            entry["minutes"] = m["minutes"]
    if action in ("approve", "reject"):
        entry["proposal"] = result["proposal"]
        if action == "approve":
            entry["basis"] = cmd.s["decisions"][-1]["body"]
    if action in ("review", "accept", "return", "reopen", "withdraw", "correct", "expire_memory"):
        entry["reason"] = data["reason"]
    if "memory" in result:
        entry["memory"] = result["memory"]
    if action=="submit" and result.get("frozen"):
        entry["submission"] = cmd.tasks[cmd.key]["submission"]
    if action in ("review","accept","return") and "trace" in data:
        entry["trace"] = data["trace"]
    return entry


WAIT = {"等待处理", "待认领", "已阻塞", "待审查", "待验收", "退回"}


def count_attempts(sample, frame, ledger, action):
    # 新事件用执行代次。旧事件用成果版次匹配，按调用首次出现的版次归属迟到的核账。
    generation = ("epoch",frame["epoch"]) if "epoch" in frame else ("version",frame.get("version"))
    for cid, call in ledger.items():
        origin = sample["origins"].setdefault(cid, ("epoch",call["epoch"])
                                               if call.get("epoch") is not None else generation)
        if call.get("outcome")=="失败":
            sample["failed"].add(origin)
    if action=="return":
        sample["returned"].add(generation)
    if action=="accept":
        sample["accepted"].add(generation)


def attempt_summary(x):
    if not x["history_complete"]:
        return None
    failed = x["returned"] | x["failed"]
    # 同一执行代次即使多支失败或同时退回，也只贡献一个失败样本。
    passed = x["accepted"] - failed
    total = len(passed)+len(failed)
    return dict(passed=len(passed), failed=len(failed), returned=len(x["returned"]),
                execution_failed=len(x["failed"]), total=total, rate=len(passed)/total if total else None)


def replay(rows, s, allowed, actor, private):
    events, tasks = [], {}
    for row in rows:
        action, who, at = row["action"], row["actor"], row["at"]
        detail = json.loads(row["detail"])
        stamp = detail.get("playback", {})
        hidden = actor != "owner" and (action in private or
                 detail.get("private") and actor not in (who, detail["private"]))
        changes = stamp.get("changes", {})
        keys = changes.keys() if changes else [row["task"]]
        for key in keys:
            if key not in allowed:
                continue
            t = s["tasks"][key]
            frame = changes.get(key, {}).copy()
            ledger = frame.pop("ledger", {})
            direct = key == row["task"]
            sample = tasks.setdefault(key, dict(start=at, last=at, wait=0, manual=0, returns=0,
                ledger={}, history_complete=action=="create" and bool(frame),
                accepted=set(), returned=set(), failed=set(), origins={}))
            count_attempts(sample, frame, ledger, action if direct else None)
            if actor != "owner":
                frame.pop("slots", None)
                frame.pop("shared", None)
                ledger = {}
            if sample.get("state") not in ("已完成","已取消") and (sample.get("paused") or sample.get("state") in WAIT):
                sample["wait"] += max(0, at-sample["last"])
            sample["last"] = at
            sample["ledger"].update(ledger)
            if frame and frame["state"] != sample.get("state"):
                sample["changed"] = at
            sample.update(frame)
            if direct:
                sample["returns"] += action == "return"
                if not hidden:
                    sample["manual"] += bool(stamp.get("human"))
            if hidden:
                continue
            event = dict(seq=row["seq"], task=key, at=at, actor=who,
                         action=action if direct else "联动", state=frame.get("state"),
                         decision=frame.get("decision"), frozen=frame.get("frozen"),
                         paused=frame.get("paused"), version=frame.get("version"),
                         holder=frame.get("holder"), reason=frame.get("reason"))
            if actor == "owner" and ledger:
                event["ledger"] = ledger
            if direct:
                if action in roundtable.ACTIONS:
                    m = t["meetings"][stamp["meeting"]-1]
                    if actor not in roundtable.audience(t, m):
                        continue
                event.update({k:v for k,v in stamp.items() if k not in ("changes", "human","submission")})
                if "submission" in stamp and actor in ("owner",t["reviewer"]):
                    event["submission"] = stamp["submission"]
            events.append(event)
    return dict(events=events, samples=[metrics(k, x, actor) for k,x in tasks.items()],
                groups=groups(tasks, actor))


def metrics(key, x, actor):
    calls = [c for c in x["ledger"].values() if c["status"] not in ("拒绝", "已核销")]
    models = set(x.get("models", [])) | {c["model"] or "未知" for c in calls}
    ok = x["history_complete"]
    cost = None
    if ok and calls and actor == "owner" and all(c["status"] == "已结算" and c["actual"] is not None for c in calls):
        cost = sum(c["actual"] for c in calls)
    state = x.get("state")
    terminal = state in ("已完成", "已取消")
    return dict(task=key, state=state, type=x.get("type"), difficulty=x.get("difficulty"),
                resources=x.get("resources"), slots=x.get("slots"), shared=x.get("shared"),
                models=sorted(models) or ["未知"], actual=cost, history_complete=ok,
                complete=state=="已完成", attempts=attempt_summary(x),
                seconds=max(0, x["changed"]-x["start"]) if ok and terminal else None,
                wait=x["wait"] if ok else None, manual=x["manual"] if ok and actor=="owner" else None,
                returns=x["returns"] if ok else None)


def groups(tasks, actor):
    buckets = {}
    for key, x in tasks.items():
        m = metrics(key, x, actor)
        dims = {k:m[k] for k in ("type", "difficulty", "resources", "slots", "shared", "models")}
        group = buckets.setdefault(json.dumps(dims), dict(dims, passed=0, cancelled=0, blocked=0, pending=0,
            missing=0, seconds=0, wait=0, returns=0, manual=0, actual=0,
            attempts=dict(passed=0,failed=0,returned=0,execution_failed=0,unknown_tasks=0)))
        attempts = group["attempts"]
        if m["attempts"] is None:
            attempts["unknown_tasks"] += 1
        else:
            for field in ("passed","failed","returned","execution_failed"):
                attempts[field] += m["attempts"][field]
        if m["state"] not in ("已完成", "已取消"):
            group["blocked" if m["state"]=="已阻塞" else "pending"] += 1
            continue
        group["passed" if m["state"] == "已完成" else "cancelled"] += 1
        group["missing"] += m["actual"] is None
        for field in ("seconds", "wait", "returns", "manual", "actual"):
            group[field] = None if None in (group[field], m[field]) else group[field]+m[field]
    for g in buckets.values():
        n = g["total"] = g["passed"] + g["cancelled"]
        attempts = g["attempts"]
        count = attempts["total"] = attempts["passed"]+attempts["failed"]
        attempts["rate"] = attempts["passed"]/count if count else None
        g["rate"] = g["passed"]/n if n else None
        g["unit"] = g["actual"]/g["passed"] if g["passed"] and not g["missing"] else None
        if not n:
            for field in ("seconds", "wait", "returns", "manual", "actual"):
                g[field] = None
        if actor != "owner":
            g["missing"] = None
            for field in ("slots", "shared"):
                g.pop(field)
    return list(buckets.values())
