"""事务内的依赖图与小型集成工作区。资源名是逻辑键，不解释为系统路径。"""
import base64
import hashlib
import re
import time


class Refused(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def validate_graph(tasks):
    # 父卡汇合等待所有子卡；只检查直接祖先会漏掉跨分支的环。
    edges = {key: set(t["depends"]) for key,t in tasks.items()}
    for key,t in tasks.items():
        if t["parent"]:
            edges[t["parent"]].add(key)
    ready = [key for key,deps in edges.items() if not deps]
    dependents = {key: [] for key in tasks}
    for key,deps in edges.items():
        for dep in deps:
            dependents[dep].append(key)
    while ready:
        key = ready.pop()
        for other in dependents[key]:
            edges[other].remove(key)
            if not edges[other]:
                ready.append(other)
    require(not any(edges.values()), "前置与父子依赖成环")


def checksum(content, kind):
    require(isinstance(content,str) and 0<len(content)<=64000, "资源内容为空或过大")
    try:
        data = base64.b64decode(content,validate=True) if kind=="exclusive" else content.encode()
    except ValueError:
        raise Refused("独占资源须为 Base64") from None
    return hashlib.sha256(data).hexdigest()


def head(resource):
    versions = resource["versions"]
    return {"version":len(versions),"sha256":versions[-1]["sha256"] if versions else None}


class Workspace:
    actions = {"lock","unlock","stage","merge","choose"}

    def __init__(self, op):
        self.op = op
        self.tasks = op.tasks
        self.spaces = op.s.setdefault("workspaces",{})

    @staticmethod
    def visible(state, allowed, actor):
        spaces = state.get("workspaces",{})
        state["workspaces"] = {k:v for k,v in spaces.items() if k in allowed}
        for resources in state["workspaces"].values():
            for resource in resources.values():
                for draft in resource["drafts"]:
                    if draft["status"]=="草稿" and actor not in ("owner",draft["actor"]):
                        draft.pop("content",None)

    def configure(self,t,d):
        resources = d.get("resources",{})
        writes = d.get("writes",[])
        require(isinstance(resources,dict) and isinstance(writes,list), "写入范围格式错误")
        if resources:
            require(t["independent"],"集成父卡必须独立复核")
            space = self.spaces[t["id"]] = {}
            for name,kind in resources.items():
                require(re.fullmatch(r"[\w-]{1,64}",name) and kind in ("text","exclusive"),
                        "资源名称或类型无效")
                space[name] = dict(kind=kind,lock=None,drafts=[],versions=[],conflicts=[])
        if writes:
            scope = self.spaces.get(t["parent"],{})
            require(all(k in scope for k in writes) and
                    set(t["executors"]) <= set(self.tasks[t["parent"]]["members"]),
                    "写入范围或父卡成员资格无效")
            t["writes"] = list(dict.fromkeys(writes))

    def release(self,t):
        for name in t.get("writes",[]):
            resource = self.spaces[t["parent"]][name]
            if resource["lock"] and resource["lock"]["task"]==t["id"]:
                resource["lock"]=None

    def obsolete(self,t,key):
        self.release(t)
        for name in t.get("writes",[]):
            resource = self.spaces[t["parent"]][name]
            for row in resource["drafts"] + resource["versions"] + resource["conflicts"]:
                if row["task"]==t["id"]:
                    row.setdefault("obsolete",key)

    def evidence(self,t):
        refs = []
        for name in t.get("writes",[]):
            r = self.spaces[t["parent"]][name]
            merged = [x for x in r["versions"] if x["task"]==t["id"] and
                      x["epoch"]==t["epoch"] and not x.get("obsolete")]
            require(merged and not any(x["task"]==t["id"] and not x.get("obsolete") and
                    not x.get("merged") for x in r["conflicts"]), "分支未合并或冲突未重验")
            for row in merged:
                self.verify(r,row)
                refs.append([name,row])
        for name,r in sorted(self.spaces.get(t["id"],{}).items()):
            require(r["versions"] and not r["versions"][-1].get("obsolete"), "集成资源缺失或过期")
            require(all(x.get("obsolete") or x.get("merged") for x in r["conflicts"]),
                    "仍有冲突未重验")
            row = r["versions"][-1]
            self.verify(r,row)
            refs.append([name,row])
        return refs

    @staticmethod
    def verify(resource,row):
        draft = resource["drafts"][row["source"]-1]
        require(not draft.get("obsolete") and
                checksum(draft["content"],resource["kind"])==row["sha256"]==draft["sha256"],
                "合并原件过期或摘要不符")

    def owns(self,lock):
        if not lock:
            return False
        t = self.tasks[lock["task"]]
        return (t["state"]=="执行中" and t["epoch"]==lock["epoch"] and
                t["holder"]==lock["actor"] and t["lease"]>time.time())

    def run(self,action,t,d):
        op = self.op
        parent = t if action=="choose" else self.tasks.get(t["parent"])
        require(parent and parent["state"] not in ("已完成","已取消","待审查","待验收")
                and not parent["paused"], "父卡不可写")
        name = d["resource"]
        r = self.spaces.get(parent["id"],{}).get(name)
        require(r and (action=="choose" or name in t.get("writes",[])), "资源未授权")
        op.audit["resource"] = name
        current = head(r)
        if action=="choose":
            sig = op.signer(parent,"decider")
            conflict = self.lookup(r["conflicts"],d["conflict"])
            require(not conflict.get("merged") and not conflict.get("obsolete") and
                    d["base"]==current and d["choice"] in ("head","draft"), "裁决对象或基线无效")
            reason=d.get("reason")
            require(isinstance(reason,str) and 0<len(reason.strip())<=1000, "缺少裁决依据")
            writer=self.tasks[conflict["task"]]
            require(writer["state"]=="执行中" and not writer["paused"] and writer["lease"]>time.time(),
                    "请先恢复冲突分支的执行权")
            ruling=dict(choice=d["choice"],base=current,signer=sig,reason=reason,epoch=writer["epoch"])
            conflict["rulings"].append(ruling)
            return dict(conflict=conflict["id"],ruling=ruling)

        op.active(t,d)
        identity = dict(task=t["id"],actor=op.a,epoch=t["epoch"])
        if action in ("lock","unlock"):
            require(r["kind"]=="exclusive","仅独占资源需要预约")
            if action=="lock":
                require(not self.owns(r["lock"]) or r["lock"]==identity,"独占资源已预约")
                r["lock"] = identity
            else:
                require(r["lock"]==identity,"非预约人")
                r["lock"] = None
            return dict(resource=name,base=current,lock=r["lock"])
        require(r["kind"]=="text" or r["lock"]==identity,"未持有独占预约")
        require(d["decision"]==op.decision(t),"决定已变化")
        base = d["base"]
        v = base["version"]
        require(type(v) is int and 0<=v<=len(r["versions"]) and
                base==dict(version=v,sha256=r["versions"][v-1]["sha256"] if v else None),
                "基线版本或摘要无效")
        if action=="stage":
            sha = checksum(d["content"],r["kind"])
            require(d["sha256"]==sha,"草稿摘要不符")
            require(not any(x.get("obsolete") and x["task"]==t["id"] and
                            x["sha256"]==sha for x in r["drafts"]), "旧原件须按新决定重做")
            draft = dict(identity,id=len(r["drafts"])+1,base=base,decision=d["decision"],
                         content=d["content"],sha256=sha,status="草稿")
            r["drafts"].append(draft)
            return dict(draft=draft["id"],sha256=sha)
        draft = self.lookup(r["drafts"],d["draft"])
        require(draft["task"]==t["id"] and not draft.get("obsolete") and
                draft["decision"]==d["decision"] and draft["sha256"]==d["sha256"] and
                checksum(draft["content"],r["kind"])==d["sha256"], "草稿归属、版本或摘要无效")
        source = draft
        conflict = None
        if draft["status"]=="冲突":
            conflict = self.lookup(r["conflicts"],draft["conflict"])
            # 重新认领后必须由决定者对新的代次再次裁决，不能沿用旧授权。
            require(conflict["rulings"] and conflict["rulings"][-1]["epoch"]==t["epoch"]
                    and conflict["rulings"][-1]["base"]==base==current,
                    "需要按当前基线裁决并重验")
            if conflict["rulings"][-1]["choice"]=="head":
                source = self.lookup(r["drafts"],r["versions"][-1]["source"])
        else:
            require(draft["status"]=="草稿" and draft["base"]==base and
                    draft["actor"]==op.a and draft["epoch"]==t["epoch"], "草稿已用、执行权或基线不符")
            if current!=base:
                cid = len(r["conflicts"])+1
                r["conflicts"].append(dict(identity,id=cid,draft=draft["id"],head=current,rulings=[]))
                draft.update(status="冲突",conflict=cid)
                return dict(status="冲突",conflict=cid,head=current)
        if current["version"] and not r["versions"][-1].get("obsolete"):
            self.verify(r,r["versions"][-1])
        row = dict(identity,version=len(r["versions"])+1,base=current,decision=d["decision"],
                   source=source["id"],sha256=source["sha256"],attempt=draft["id"])
        self.verify(r,row)
        r["versions"].append(row)
        draft.update(status="已合并")
        if conflict:
            conflict["merged"]=row["version"]
        return dict(status="已合并",base=head(r))

    @staticmethod
    def lookup(rows,i):
        require(type(i) is int and 0<i<=len(rows),"编号无效")
        return rows[i-1]
