"""固定样本用的清单调度与判断参考，Python 3.10+，无模型调用。"""




modes = ["单人", "执行加复核", "独立并行", "协作并行"]


def available(person):
    return person and person["available"] and person["authorized"] and person["ready"] is not None


def schedule(x, count, start):
    # 拓扑序给定，依次分配给最早空闲的执行槽，互斥资源等待前一次写入结束。
    free, locks, done, trace = [start] * count, {}, {}, []
    for row in x["jobs"]:
        i = min(range(count), key=free.__getitem__)
        begin = max(free[i], locks.get(row["write"], 0), *[done[j] for j in row["after"]])
        end = begin + row["minutes"]
        free[i] = locks[row["write"]] = done[row["job"]] = end
        trace.append([row["job"], x["executors"][i], begin, end])
    return max(free), trace


def estimate(x, mode):
    reasons = []
    parallel = mode in modes[2:]
    review = x["mandatory"] or mode == modes[1]
    d, r = x["decision"], x["review"]
    limit = min(len(set(x["executors"])), x["slots"], x["shared"]["limit"], len(x["jobs"]))
    count = limit if parallel else min(1, limit)
    if not x["authorized"]:
        reasons.append("数据未授权")
    if not available(d):
        reasons.append("决定者不可用")
    if count == 0:
        reasons.append("无执行资源")
    if parallel and count < 2:
        reasons.append("独立工作或实际并发不足两路")
    if mode == modes[0] and x["mandatory"]:
        reasons.append("不得省略强制复核")
    if mode == modes[2] and x["linked"]:
        reasons.append("不能独立提交，须同步决定")
    if review and not available(r):
        reasons.append("无合格复核者")
    if x["budget"] is None:
        reasons.append("预算未知")
    plan = dict(mode=mode, reasons=reasons, minutes=None, cost=None, executors=count)
    if reasons:
        return plan
    prep = max(d["ready"], x["prepare"])
    split = x["split"] if parallel else 0
    comm = (x["communication"] if parallel else 0) + (x["sync"] if mode == modes[3] else 0)
    finish, trace = schedule(x, count, prep + split)
    freeze = finish + comm + x["integration"] + x["retest"]
    if review and r["id"] in {line[1] for line in trace}:
        reasons.append("复核者是实际贡献者")
        return plan
    wait = max(0, r["ready"] - freeze) if review else 0
    minutes = freeze + wait + (x["review_minutes"] if review else 0)
    cost = sum(j["minutes"] for j in x["jobs"]) + split + comm
    if review and r["kind"] == "Agent":
        cost += x["review_minutes"]
    if cost > x["budget"]:
        reasons.append("费用上界超过预算")
    if minutes > x["deadline"]:
        reasons.append("超过截止时间")
    plan.update(minutes=minutes, cost=cost, jobs=trace, decision_extra=prep-x["prepare"],
                freeze=freeze, review_wait=wait, reviewer=r["id"] if review else None)
    return plan


def evaluate(x):
    if x["rule"] != "M07-1.0":
        raise ValueError("规则不匹配")
    plans = [estimate(x, m) for m in modes]
    feasible = [p for p in plans if not p["reasons"]]
    best = min(feasible, key=lambda p:(p["minutes"], p["cost"], p["executors"])) if feasible else None
    for p in feasible:
        if p != best:
            p["reasons"].append("历时较长" if p["minutes"] > best["minutes"] else "同耗时优先低成本和少人")
    return dict(mode=best["mode"] if best else "等待", minutes=best["minutes"] if best else None,
                lead=x["executors"][0] if best else None, candidates=plans)
