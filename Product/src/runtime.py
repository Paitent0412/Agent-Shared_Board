"""注入式受信宿主。预装的两个演练端点只做本地计算，不访问网络或进程。"""
from dataclasses import dataclass
import re

from adapter import Endpoint, Fault
from board import OWNER, Refused, digest, require
from bindings import safe_name
from exchange import STEPS
from worker import Answer, Work, Runner


@dataclass(frozen=True)
class Route:
    endpoint: Endpoint
    models: tuple
    group: str
    credential: str = "none"
    destination: str = "local"
    slots: int = 1
    cap: int = 10**12
    bound: int = 0
    max_calls: int = 10**12
    # 仅本机、无费用的就绪检查，返回固定故障码或 None。
    check: object = None

    def describe(self, name):
        description = self.endpoint.describe()
        for item in (name, self.group, self.credential, self.destination, *self.models):
            safe_name(item)
        require(self.models and all(type(v) is int and 0 <= v <= 10**12
                for v in (self.slots,self.cap,self.bound,self.max_calls))
                and self.slots > 0 and self.bound <= self.cap, "宿主限额无效")
        if hasattr(self.endpoint.provider,"profile"):
            description["profile"]=self.endpoint.provider.profile
        return dict(description, name=name, models=list(self.models), group=self.group,
                    credential=self.credential, destination=self.destination, bound=self.bound,
                    policy=dict(slots=self.slots, cap=self.cap, max_calls=self.max_calls))

    def diagnostic(self):
        try:
            if self.endpoint.driver == "push" and self.endpoint.level != "L0" and not callable(self.endpoint.provider):
                return "宿主已退出或未加载适配器，请检查连接"
            code = self.check() if self.check else None
            if not self.endpoint.simulated and not self.check:
                return "未提供本机能力证据，请在受信宿主核实"
            if not code:
                return ""
            return {"path":"程序路径无效，请在宿主修正安装位置",
                    "credential":"凭据缺失或失效，请在宿主重新授权",
                    "destination":"目的地未获准，请核对宿主白名单",
                    "exit":"宿主已退出，请重启并检查连接",
                    "interactive":"此版本未提供非交互入口，请升级 CLI",
                    "timeout":"连接超时，请检查服务状态",
                    "silent":"模型无回应，请检查模型服务"}.get(code, "无法验证连接，请检查宿主")
        except Exception:
            return "就绪检查失败，请检查受信宿主"


def practice(work):
    """合成出库单的离线判例。计算仅依赖该身份的材料和实际收到的留言。"""
    payload, = work.inputs
    material = payload["input"]
    incoming = payload["message"]
    if not incoming:
        output = "请告知本批次每箱件数及规则版本。"
    elif work.jobs[0] == "答复":
        output = material
    else:
        order = re.search(r"(\d{1,6})\s*箱.*?(\d{1,6})\s*件", material)
        rule = re.search(r"每箱\s*(\d{1,6})\s*件", incoming["body"])
        if not (order and rule):
            raise ValueError("样本格式不符")
        boxes, extra = map(int, order.groups())
        units = int(rule[1])
        output = (f"据答复 #{incoming['id']}（{incoming['body']}），"
                  f"{boxes} × {units} + {extra} = {boxes*units+extra} 件")
    return Answer(output, 0, {})


def practice_routes():
    return {f"demo-{kind}":Route(Endpoint(kind,"1","push","L1",True,practice),
            ("offline",), "demo") for kind in ("CLI","API")}


class Runtime(Runner):
    """push 和 pull 使用同一取件事务。调用结果未知时只允许原调用核账。"""
    def __init__(self, board, project, routes=None, notify=None):
        super().__init__(board, project, {})
        self.notify=notify or (lambda:None)
        self.routes = practice_routes() if routes is None else dict(routes)
        self.specs = {name:r.describe(name) for name,r in self.routes.items()}
        groups = {}
        for spec in self.specs.values():
            require(groups.setdefault(spec["group"],spec["policy"]) == spec["policy"],
                    "同一额度组的共享策略必须一致")

    def configure(self, action, data, rid, session):
        who = data["actor"]
        request = dict(actor=who, epoch=data.get("epoch"))
        if action == "bind_agent":
            name = data["route"]
            require(name in self.specs, "目的地未获准，请使用宿主清单")
            spec = self.specs[name]
            require(data["revision"] == digest(spec), "宿主档案已更新，请刷新")
            request.update(spec=spec, model=data["model"], scope=data["scope"], seconds=data["seconds"])
            for k in ("transfer","external","paid"):
                request[k] = data.get(k) is True
        elif action == "check_agent":
            m = self.board.snapshot(self.project)["members"][who]
            spec = m["binding"]["spec"]
            diagnostic = self.diagnose(spec)
            request.update(spec=spec, verified=not diagnostic,
                           diagnostic=diagnostic or ("离线模拟可用" if spec["simulated"] else "宿主已验证"))
        return self.board.apply(self.project, OWNER, action, request, rid=rid, session=session, internal=True)

    def diagnose(self, spec):
        name = spec["name"]
        if name not in self.routes or spec != self.routes[name].describe(name):
            return "适配器缺失或版本变化，请重新绑定"
        return self.routes[name].diagnostic()

    def decorate(self, state):
        state["routes"] = [dict(spec, revision=digest(spec)) for spec in self.specs.values()]
        for m in state["members"].values():
            binding = m.get("binding")
            if binding and binding["spec"] != self.specs.get(binding["spec"]["name"]):
                binding.update(available=False, ready=False, diagnostic="适配器变化，请重新绑定")

    def begin(self, data, rid, session):
        if data.get("simulated") and self.routes and all(r.endpoint.provider is practice
                                                         for r in self.routes.values() if r.endpoint.simulated):
            require(re.search(r"\d{1,6}\s*箱.*?\d{1,6}\s*件", data["inputA"])
                    and re.search(r"每箱\s*\d{1,6}\s*件", data["inputB"]) and len(data["inputB"])<=1000,
                    "离线预演请按示例填写箱数、散件数与每箱件数")
        return self.board.apply(self.project, OWNER, "exchange_create", data, rid=rid,
                                session=session, internal=True)

    def take(self, task, driver, actor):
        state = self.board.snapshot(self.project, task=task)
        x = state["exchanges"][task]
        spec = state["members"][actor]["binding"]["spec"]
        issue = self.diagnose(spec)
        require(not issue, issue)
        item = self.control("exchange_take", task=task, step=x["step"], actor=actor,
                            driver=driver, spec=spec)
        self.notify()
        current = self.board.snapshot(self.project, task=task)
        row = next(c for c in current["calls"] if c["id"] == item["id"])
        message = next(({k:m[k] for k in ("id","thread","body","sender")}
                        for m in current["messages"] if m["id"] == row["incoming"]), None)
        decision = next((d["body"] for d in current["decisions"] if d["id"] == row["decision"]), None)
        payload = dict(input=x["inputs"][actor], message=message, decision=decision)
        work = Work(task,task,row["id"],actor,row["model"],spec["name"],row["session"],
                    row["epoch"],(STEPS[row["step"]],),row["decision"],None,row["bound"],(),
                    tuple(state["members"][actor]["binding"]["scope"]),(payload,),
                    project=self.project,driver=driver,adapter_version=spec["version"])
        return self.routes[spec["name"]].endpoint.take(work) if driver=="pull" else work

    def complete(self, work, answer, failure=None):
        require(work.project == self.project, "回执项目不匹配")
        try:
            if failure:
                raise failure
            answer = self.routes[work.adapter].endpoint.validate(answer)
            usage = {k:v for k,v in answer.usage.items()
                     if k in ("input","output","tokens") and type(v) is int and v>=0}
            body = dict(actual=answer.actual, output=answer.output, usage=usage,
                        execution_session=answer.execution_session)
            if answer.metadata:
                body["metadata"]={k:v for k,v in answer.metadata.items()
                                  if k in ("receipt","observed","cost_basis","exit_code","receipt_digest")}
        except Exception as exc:
            body = dict(actual=None, usage={}, failure=str(exc) if isinstance(exc, Fault) else "回执无效")
            if isinstance(exc,Fault) and exc.code=="credential":
                body["reauthorize"]=True
        return self.board.apply(self.project, OWNER, "exchange_finish",
            dict(task=work.task, id=work.call, actor=work.actor, session=work.session,
                 epoch=work.epoch, route=work.adapter, model=work.model,
                 driver=work.driver, version=work.adapter_version, **body),
            rid="finish-"+work.call, session="runtime", internal=True)

    def cancel(self, task, call):
        state=self.board.snapshot(self.project,task=task)
        row=next((c for c in state["calls"] if c["id"]==call),None)
        require(row and row["status"]=="已发送" and row.get("adapter")=="CLI"
                and row.get("route") in self.routes, "该进程不在本次运行中")
        provider=self.routes[row["route"]].endpoint.provider
        require(callable(getattr(provider,"cancel",None)) and provider.cancel(call),"进程已退出或属于其他宿主")
        return dict(cancelled=call)

    def resume(self, task):
        before = self.board.snapshot(self.project, task=task)["exchanges"][task]
        try:
            status = self.drive(task)
            if status != "等待外部宿主取件":
                return status
        except Refused as exc:
            status = str(exc)
        current = self.board.snapshot(self.project,task=task)["exchanges"][task]
        if current["pending"] and current["pending"] != before["pending"]:
            return current["status"]
        return self.control("exchange_wait", task=task, step=current["step"],
                            pending=current["pending"], reason=status)["status"]

    def drive(self, task):
        """由用户启动一次。遇到 pull 等待宿主，已结算的调用只回放业务动作。"""
        while True:
            state = self.board.snapshot(self.project, task=task)
            x = state["exchanges"][task]
            if x["pending"]:
                row = next(c for c in state["calls"] if c["id"] == x["pending"])
                if row["status"] != "已结算":
                    return x["status"]
                self.board.apply(self.project, OWNER, "exchange_apply", dict(task=task,id=row["id"]),
                                 rid="apply-"+row["id"], session="runtime", internal=True)
                continue
            if x["step"] >= x["rounds"]:
                return x["status"]
            actor = x["b"] if x["step"] == 1 else x["a"]
            spec = state["members"][actor]["binding"]["spec"]
            if spec["driver"] == "pull":
                return "等待外部宿主取件"
            work = self.take(task, "push", actor)
            try:
                answer = self.routes[work.adapter].endpoint.start(work)
            except Exception as exc:
                self.complete(work, None, exc)
            else:
                self.complete(work, answer)
