"""受信单用户的独立节点端口。中心持有唯一写权，节点只能处理清单中的文件。"""
import base64
import hashlib
import os
import re
import secrets
import time
from pathlib import Path

import dispatch
import playback
import review
from board import Operation, OWNER, Refused, check_member, digest, member, packed, require, string

LIMIT = 2 * 1024 * 1024
LABEL = re.compile(r"[A-Za-z0-9_-]{1,64}")
SHA = re.compile("[0-9a-f]{64}")


def relative(name):
    require(isinstance(name,str) and 0<len(name)<=240,"文件名无效")
    parts=name.split("/")
    require(all(part and part.rstrip(". ")==part and not os.path.isreserved(part)
                and not re.search(r'[\\:<>"|?*\x00-\x1f]',part) for part in parts),"路径越界或无效")
    return parts


def safe_path(root,name):
    root=Path(root).resolve(strict=True)
    path=root
    for part in relative(name):
        path=path/part
        require(not path.is_symlink() and not path.is_junction(),"不接受链接")
    require(path.resolve().is_relative_to(root),"文件越界")
    return path


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def read_source(root, name, expected):
    path=safe_path(root,name)
    require(path.is_file() and path.stat().st_size<=LIMIT and path.stat().st_nlink==1,"文件不可传输")
    data=path.read_bytes()
    require(len(data)<=LIMIT and checksum(data)==expected,"授权文件摘要已改变")
    return data


def publish(root,name,data):
    """在同目录落盘，用独占链接发布，事务失败时仅可能留下未登记的孤立文件。"""
    target=safe_path(root,name)
    target.parent.mkdir(parents=True,exist_ok=True)
    tmp=target.with_name(".part-"+secrets.token_hex(16))
    try:
        with tmp.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.link(tmp,target)
    finally:
        tmp.unlink(missing_ok=True)


def positive(value,limit=86400):
    require(type(value) is int and 0<value<=limit,"阈值或资源量无效")
    return value


def tags(values):
    require(isinstance(values,list) and len(values)<=64,"能力或授权列表无效")
    return sorted({string(v,64) for v in values})


def policy(s, root, actor, rule):
    key=rule["task"]
    t=s["tasks"].get(key)
    require(t and actor in t["executors"] and not t.get("needs") and not t.get("writes"),
            "仅可授权给该任务的普通执行者")
    source=rule["input"]
    require(relative(source)[0]=="Workflow" and len(relative(rule["output"]))==1,"清单路径不合规")
    require(SHA.fullmatch(rule["sha256"]),"无效摘要")
    read_source(root,source,rule["sha256"])
    return dict(task=key,input=source,sha256=rule["sha256"],output=rule["output"],
                software=tags(rule["software"]),compute=positive(rule["compute"]),
                data=string(rule["data"],64),tools=tags(rule["tools"]),
                decision=Operation(s,root,OWNER,"check",True).decision(t))


def eligible(node,rule,now):
    require(node["enabled"] and node["until"]>now,"节点已撤销或授权到期")
    require(now<node["seen"]+node["timeout"],"节点离线")
    require(rule["data"] in node["data"] and set(rule["tools"])<=set(node["tools"]),"数据或工具未授权")
    for grant in (node,node["reported"]):
        require(set(rule["software"])<=set(grant["software"]) and grant["compute"]>=rule["compute"],
                "软件或算力不足")


class Hub:
    """本机管理调用与证书端口分离。绝不把通用工作台令牌交给节点。"""
    def __init__(self,board,project):
        self.board=board
        self.project=project

    def admin(self, action, **data):
        return self._request(None,action,data)

    def remote(self, fingerprint, action, data):
        require(isinstance(fingerprint,str) and SHA.fullmatch(fingerprint),"无效节点证书")
        return self._request(fingerprint,action,data)

    def _request(self,fingerprint,action,data):
        try:
            with self.board.tx(True) as c:
                s,root=self.board.load(c,self.project,OWNER)
                net=s.setdefault("network",dict(nodes={},jobs={},receipts={},audit=[]))
                def audit(kind,node,task=None,**detail):
                    net["audit"].append(dict(seq=len(net["audit"])+1,at=time.time(),
                                             action=kind,node=node,task=task,**detail))
                tx=Exchange(s,root,c,net,audit)
                if fingerprint is None:
                    previous=len(net["audit"])
                    result=tx.manage(action,data)
                    if action=="status" or (action=="sweep" and previous==len(net["audit"])):
                        return result
                else:
                    result=tx.serve(fingerprint,action,data)
                c.execute("UPDATE projects SET state=? WHERE pid=?",(packed(s),self.project))
                return result
        except (Refused,KeyError,TypeError,ValueError,OSError) as exc:
            reason=str(exc) if isinstance(exc,Refused) else "请求或文件无效"
            # 拒绝记录单独提交，无法使失败事务中的分配或成果生效。
            with self.board.tx(True) as c:
                c.execute("CREATE TABLE IF NOT EXISTS node_denials(pid TEXT,at REAL,peer TEXT,reason TEXT)")
                c.execute("INSERT INTO node_denials VALUES(?,?,?,?)",
                          (self.project,time.time(),fingerprint or "admin",reason))
            raise Refused(reason) from exc


class Exchange:
    def __init__(self,s,root,c,net,audit):
        self.s,self.root,self.c,self.net,self.audit=s,root,c,net,audit
        self.nodes,self.jobs=net["nodes"],net["jobs"]
        self.now=time.time()

    def command(self,who,session,action,**data):
        cmd=Operation(self.s,self.root,who,session,True)
        before=playback.frames(cmd)
        result=cmd.run(action,data)
        if action in ("file","submit"):
            require("不同会话" not in cmd.tasks[cmd.key]["extra"] or review.session_key(session),"缺少执行会话")
            review.contribute(cmd.tasks[cmd.key],who,session,self.s["members"][who]["model"],action)
        detail=dict(cmd.audit,session=session,result=result,playback=playback.record(cmd,before,action,data,result))
        self.c.execute("INSERT INTO events(pid,task,actor,at,action,detail) VALUES(?,?,?,?,?,?)",
                       (self.s["id"],cmd.key,who,time.time(),action,packed(detail)))
        return result

    def release(self,key,why):
        job=self.jobs.pop(key)
        t=self.s["tasks"][key]
        t.pop("remote",None)
        if t["state"]=="执行中" and t["epoch"]==job["epoch"]:
            self.command(OWNER,"node-admin","reopen",task=key,reason=why)
        self.audit("释放",job["node"],key,epoch=job["epoch"],reason=why)

    def sweep(self):
        for key,job in list(self.jobs.items()):
            n=self.nodes[job["node"]]
            t=self.s["tasks"][key]
            decision=Operation(self.s,self.root,OWNER,"check",True).decision(t)
            if (self.now>=min(job["until"],n["until"],n["seen"]+n["timeout"]) or
                    decision!=n["rules"][key]["decision"] or
                    t["state"]!="执行中" or t["epoch"]!=job["epoch"] or not n["enabled"]):
                self.release(key,"节点超时或执行代次失效")

    def manage(self,action,d):
        if action=="status":
            exists=self.c.execute("SELECT 1 FROM sqlite_master WHERE name='node_denials'").fetchone()
            denied=[dict(x) for x in self.c.execute("SELECT * FROM node_denials WHERE pid=? ORDER BY rowid",
                    (self.s["id"],))] if exists else []
            return dict(self.net,denied=denied)
        self.sweep()
        if action=="sweep":
            return dict(active=len(self.jobs))
        if action=="member":
            who=d["actor"]
            require(LABEL.fullmatch(who) and who not in self.s["members"],"身份已登记或无效")
            self.s["members"][who]=member(grant=string(d["grant"]),until=self.now+positive(d["seconds"],31536000))
            self.audit("member",who)
            return dict(actor=who)
        name=d["node"]
        require(LABEL.fullmatch(name),"无效节点编号")
        if action=="grant":
            actor=d["actor"]
            require(actor!=OWNER,"不得把负责人身份交给节点")
            require(check_member(self.s,actor)["kind"]=="人","节点仅绑定单用户的本地终端身份")
            pin=d["fingerprint"]
            require(SHA.fullmatch(pin) and all(n["pin"]!=pin for n in self.nodes.values()),"证书已登记或无效")
            require(name not in self.nodes and not any(n["enabled"] and n["actor"]==actor for n in self.nodes.values()),
                    "节点名或执行者已绑定")
            rules=[policy(self.s,self.root,actor,x) for x in d["files"]]
            require(rules and len({r["task"] for r in rules})==len(rules),"任务清单为空或重复")
            self.nodes[name]=dict(pin=pin,actor=actor,software=tags(d["software"]),compute=positive(d["compute"]),
                tools=tags(d["tools"]),data=tags(d["data"]),seen=0,enabled=True,timeout=positive(d["timeout"]),
                until=self.now+positive(d["seconds"],31536000),rules={x["task"]:x for x in rules})
        elif action=="revoke":
            n=self.nodes[name]
            n["enabled"]=False
            for key,job in list(self.jobs.items()):
                if job["node"]==name:
                    self.release(key,"节点撤销")
        elif action=="assign":
            n=self.nodes[name]
            who=n["actor"]
            check_member(self.s,who)
            key=d["task"]
            rule=n["rules"].get(key)
            require(rule,"任务不在授权清单")
            eligible(n,rule,self.now)
            t=self.s["tasks"][key]
            require(key not in self.jobs and not any(j["node"]==name for j in self.jobs.values()),"已有有效派发")
            require(not any(x["task"]==key and x["status"] in dispatch.OPEN for x in self.s["calls"]),"先核对未结动作")
            require(policy(self.s,self.root,who,rule)==rule,"决定或文件已改变，须重新授权")
            session=n["session"]
            result=self.command(who,session,"claim",task=key)
            ttl=min(n["until"],self.now+positive(d["seconds"]),self.s["members"][who]["until"] or float("inf"))
            job=dict(node=name,task=key,session=session,epoch=result["epoch"],until=ttl,code=secrets.token_hex(16))
            self.jobs[key]=job
            t.update(lease=ttl,remote=name)
            self.audit(action,name,key,epoch=job["epoch"],until=ttl)
            return dict(job)
        else:
            raise Refused("未知管理操作")
        self.audit(action,name)
        return dict(node=name,enabled=self.nodes[name]["enabled"])

    def serve(self,pin,action,d):
        found=next(((key,n) for key,n in self.nodes.items() if n["pin"]==pin),None)
        require(found,"未登记证书")
        name,n=found
        require(n["enabled"] and n["until"]>self.now,"节点已撤销或授权到期")
        actor=n["actor"]
        check_member(self.s,actor)
        require(d.get("project")==self.s["id"],"项目不符")
        if action=="sync":
            # 先处理上次失联。迟到心跳绝不能复活已超时的代次。
            self.sweep()
            session=string(d["session"],128)
            active=[job for job in self.jobs.values() if job["node"]==name]
            require(not active or session==n["session"],"活动租约会话不符")
            require(review.session_key(session),"无效会话")
            n.update(seen=self.now,session=session,reported=dict(software=tags(d["software"]),compute=positive(d["compute"])))
            self.audit(action,name)
            receipts=[v["result"] for v in self.net["receipts"].values() if v["node"]==name]
            return dict(node=name,jobs=active,receipts=receipts,server_time=self.now)
        require(action in ("fetch","submit"),"不允许的节点操作")
        key=d["task"]
        token=d["code"]
        if action=="submit" and token in self.net["receipts"]:
            receipt=self.net["receipts"][token]
            require(receipt["node"]==name and receipt["request"]==digest(d),"回执与原请求不一致")
            return receipt["result"]
        job=self.jobs.get(key)
        require(job and job["node"]==name and token==job["code"] and job["session"]==d["session"] and
                type(d["epoch"]) is int and d["epoch"]==job["epoch"],"执行权已失效")
        t=self.s["tasks"][key]
        rule=n["rules"][key]
        eligible(n,rule,self.now)
        require(not (t["paused"] or self.s["paused"]) and t["state"]=="执行中" and
                t["epoch"]==job["epoch"] and job["until"]>self.now and t["holder"]==actor and
                Operation(self.s,self.root,actor,job["session"],True).decision(t)==rule["decision"],"任务已停止或依据已变")
        source=read_source(self.root,rule["input"],rule["sha256"])
        if action=="fetch":
            require(d.get("path",rule["input"])==rule["input"],"文件不在白名单")
            self.audit(action,name,key,sha256=rule["sha256"])
            return dict(rule,content=base64.b64encode(source).decode("ascii"))
        require(d["path"]==rule["output"] and d["input_sha256"]==rule["sha256"],"回传路径或输入不符")
        raw=base64.b64decode(d["content"],validate=True)
        require(len(raw)<=LIMIT and checksum(raw)==d["sha256"],"回传摘要或大小不符")
        body=string(d["body"])
        path=f"Workflow/节点成果/{key}/{job['epoch']}/{secrets.token_hex(8)}/{rule['output']}"
        publish(self.root,path,raw)
        args=dict(task=key,epoch=job["epoch"])
        f=self.command(actor,job["session"],"file",**args,path=path,source=name)
        require(f["sha256"]==d["sha256"],"落盘摘要不符")
        result=self.command(actor,job["session"],"submit",**args,body=body)
        require(time.time()<min(job["until"],n["seen"]+n["timeout"]),"提交期间执行权已过期")
        result.update(path=path,sha256=f["sha256"])
        self.net["receipts"][token]=dict(node=name,request=digest(d),result=result)
        self.jobs.pop(key)
        t.pop("remote",None)
        self.audit(action,name,key,epoch=job["epoch"],sha256=f["sha256"])
        return result
