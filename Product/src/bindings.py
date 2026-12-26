"""所有运行绑定只引用受信宿主提供的档案。浏览器不能指定命令、URL 或秘密。"""
import time
import re

from integration import require
import portal

ACTIONS = {"bind_agent", "check_agent", "disable_agent"}
SCOPES = {"input", "thread", "decision"}


def safe_name(value):
    require(isinstance(value, str) and re.fullmatch(r"[\w.:-]{1,64}", value)
            and not re.match(r"(?i)(sk-|ghp_|github_pat_|bearer|AKIA)", value),
            "请只填写公开编号，凭据须在受信宿主中配置")
    return value


def verified(s, who):
    from board import check_member
    check_member(s, who)
    binding = s.get("bindings", {}).get(who)
    require(binding and binding["epoch"] == s["hosts"][who]["epoch"], "运行授权已变，请重新绑定")
    proof = binding.get("proof")
    require(proof and proof["expires"] > time.time() and proof["epoch"] == binding["epoch"]
            and proof["generation"] == s.get("generation", 0), "请重新检查连接")
    require(proof["level"] != "L0", "L0 仅支持人工查询")
    return binding


def manage(cmd, action, data):
    from board import check_member
    cmd.owner()
    require(cmd.internal, "仅受信宿主可管理运行绑定")
    s = cmd.s
    who = safe_name(data["actor"])
    entries = s.setdefault("bindings", {})
    old = entries.get(who)
    host = s.get("hosts", {}).get(who)
    if action == "bind_agent":
        spec = data["spec"]
        model = safe_name(data["model"])
        require(model in spec["models"], "型号不在宿主批准清单内")
        scope = data["scope"]
        require(isinstance(scope, list) and scope and set(scope) <= SCOPES, "请选择可读范围")
        require(data.get("external", False) is True or spec["simulated"], "请明确授权外发目的地及资料")
        require(data.get("paid", False) is True or not spec["bound"], "请明确授权付费调用上限")
        require(not host or old or (data.get("transfer") is True and not host["rights"]),
                "请先撤回维护委托并明确交接旧入口")
        require(not any(t["state"] == "执行中" and who == t["holder"] and
                        t["id"] not in s.get("exchanges", {}) for t in cmd.tasks.values()),
                "请先交接原任务")
        result = portal.manage(cmd, "host_save", dict(
            actor=who, model=model, adapter=spec["kind"], epoch=data.get("epoch"),
            grant="运行绑定 · " + " / ".join(sorted(set(scope))), seconds=data["seconds"]), binding=True)
        entries[who] = dict(spec=spec, scope=sorted(set(scope)), epoch=result["epoch"],
                            external=not spec["simulated"], paid=bool(spec["bound"]))
        return result
    require(old and host["epoch"] == data["epoch"], "请刷新运行绑定")
    if action == "disable_agent":
        old.pop("proof", None)
        return portal.manage(cmd, "host_revoke", data, binding=True)
    check_member(s, who)
    cmd.audit["private"] = "owner"
    old.pop("proof", None)
    old["diagnostic"] = data["diagnostic"]
    if data.get("verified"):
        require(data["spec"] == old["spec"] and old["epoch"] == host["epoch"], "适配器变化，请重新绑定")
        now = time.time()
        old["proof"] = dict(at=now, expires=min(now+900, s["members"][who]["until"]),
                            generation=s.get("generation", 0), epoch=old["epoch"],
                            level=old["spec"]["level"], version=old["spec"]["version"])
    return dict(diagnostic=old["diagnostic"])


def project(s, actor, allowed):
    entries = s.pop("bindings", {})
    exchanges = s.pop("exchanges", {})
    if actor != "owner":
        return
    s["exchanges"] = {k:v for k,v in exchanges.items() if k in allowed}
    for who, binding in entries.items():
        m = s["members"][who]
        m["binding"] = binding
        proof = binding.get("proof")
        binding["available"] = bool(m["active"] and proof and proof["expires"] > time.time() and
                                    proof["epoch"] == m["host"]["epoch"] and
                                    proof["generation"] == s.get("generation", 0))
        binding["busy"] = any(c["actor"] == who and c["status"] == "已发送" for c in s["calls"])
        binding["ready"] = (binding["available"] and not binding["busy"] and proof["level"] != "L0"
                            and not s["paused"] and {"input","thread"} <= set(binding["scope"])
                            and not any(c["status"] == "待核账" for c in s["calls"]))
