"""本地受信宿主。事件驱动的后台处理，不从任务正文加载程序或命令。"""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
import threading
import time

from board import OWNER, Refused
from dispatch import shared_result


@dataclass(frozen=True)
class Work:
    ticket: str
    task: str
    call: str
    actor: str
    model: str
    adapter: str
    session: str
    epoch: int
    jobs: tuple
    decision: str | None
    checkpoint: dict | None
    bound: int
    tools: tuple
    data: tuple
    inputs: tuple = ()
    project: str | None = None
    driver: str | None = None
    adapter_version: str | None = None


@dataclass(frozen=True)
class Answer:
    output: str
    actual: int | None
    usage: dict
    execution_session: str | None = None
    metadata: dict | None = None


class Runner:
    """一次派发必须先原子取走预留。已发送的记录在恢复时不会再次调用。"""
    def __init__(self,board,project,providers):
        self.board=board
        self.project=project
        self.providers=dict(providers)
        self.changed=False
        self.errors=[]

    def control(self,action,**data):
        result=self.board.apply(self.project,OWNER,action,data,session="scheduler",internal=True)
        self.changed=True
        return result

    def relay(self,row,progress,next_step,reason,ticket):
        """由受信策略在核对输出后调用。先保存、撤销写权，最后通知接班人。"""
        return self.control("relay",task=row["task"],id=row["id"],epoch=row["epoch"],
                            session=row["session"],output=row.get("output"),progress=progress,
                            next=next_step,reason=reason,ticket=ticket)

    def execute(self,task,call_id):
        # 不复用 dispatch 的请求号。对同一调用再次取走预留将被事务拒绝。
        row=self.control("dispatch",task=task,id=call_id)
        if row["status"]!="已发送":
            return row
        try:
            state=self.board.snapshot(self.project,row["actor"],task=task)
            t=state["tasks"][task]
            if t["epoch"]!=row["epoch"] or not t["work_enabled"] or t["lease"]<=time.time():
                raise Refused("执行权已撤回")
            point=t.get("checkpoints",[])
            inputs=()
            if row.get("requires"):
                batch=self.board.snapshot(self.project,task=task)["calls"]
                inputs=tuple(shared_result(c) for c in batch if c["id"] in row["requires"])
            work=Work(row["ticket"],task,call_id,row["actor"],row["model"],row["adapter"],
                      row["session"],row["epoch"],tuple(row["jobs"]),
                      row["decision"],point[-1] if point else None,
                      row["bound"],tuple(t["needs"]["tools"]),tuple(t["needs"]["data"]),inputs)
            answer=self.providers[(work.adapter,work.model)](work)
            actual,output,usage=answer.actual,answer.output,answer.usage
        except Exception:
            # 不将供应商异常正文（可能含凭据）写入共享日志。
            self.control("finish",task=task,id=call_id,actual=None)
            raise
        # 结果入账失败不能伪装成供应商无答复，再用空回执覆盖。
        return self.control("finish",task=task,id=call_id,actual=actual,output=output,usage=usage,
                            execution_session=getattr(answer,"execution_session",None))

    def run_ticket(self,task,ids,results,failures):
        """每完成一笔就重新检查就绪队列，不等待其他无关分支。"""
        running={}
        with ThreadPoolExecutor(max_workers=len(ids)) as pool:
            while True:
                rows=[c for c in self.board.snapshot(self.project,task=task)["calls"] if c["id"] in ids]
                done={c["id"] for c in rows if c["status"]=="已结算" and c.get("output")}
                busy={}
                for row in rows:
                    if row["status"]=="已发送" or row["id"] in running.values():
                        key=row.get("slot",row["id"])
                        busy[key]=busy.get(key,0)+1
                for row in rows:
                    cid=row["id"]
                    key=row.get("slot",cid)
                    if (row["status"]!="在途" or cid in running.values()
                            or busy.get(key,0)>=row.get("peak",1)
                            or not set(row.get("requires",[])+row.get("serial",[]))<=done):
                        continue
                    if (row["adapter"],row["model"]) not in self.providers:
                        try:
                            results.append(self.control("release",task=task,id=cid,reason="未安装适配器"))
                        except Refused:
                            pass
                        break
                    busy[key]=busy.get(key,0)+1
                    running[pool.submit(self.execute,task,cid)]=cid
                if not running:
                    return
                complete,_=wait(running,return_when=FIRST_COMPLETED)
                for future in complete:
                    future_cid=running.pop(future)
                    try:
                        results.append(future.result())
                    except Refused:
                        # 其他宿主可能已经领取。下次扫描再看，避免对暂停的任务空转。
                        ids.discard(future_cid)
                    except Exception as exc:
                        ids.discard(future_cid)
                        failures.append(exc)
                        self.errors.append(type(exc).__name__)

    def run_once(self,level="L2"):
        self.changed=False
        self.errors=[]
        failures=[]
        state=self.board.snapshot(self.project)
        results=[]
        if state["paused"]:
            return results
        for t in state["tasks"].values():
            if t.get("needs") and t["state"]=="执行中" and t["lease"]<=time.time():
                try:
                    self.control("expire",task=t["id"],epoch=t["epoch"],reason="执行权到期")
                except Refused:
                    pass
        for q in state.get("queue",[]):
            task=q["task"]
            if q["level"]!=level or q["status"] not in ("排队","已分配") or state["tasks"][task]["paused"]:
                continue
            try:
                if q["status"]=="排队":
                    q=self.control("allocate",task=task,ticket=q["ticket"],
                                   installed=[list(key) for key in self.providers])
                if q["status"]!="已分配":
                    continue
                self.run_ticket(task,set(q["calls"]),results,failures)
            except Refused:
                # 另一宿主已取走、暂停或已撤权。保留已发现场。
                continue
        if failures and not results:
            raise failures[0]
        return results

    def deliver(self,callback,level="L2"):
        """按调用号领取本地成果，失败只延后回调，绝不重发外部请求。"""
        state=self.board.snapshot(self.project)
        errors=[]
        if state["paused"]:
            return errors
        tickets={q["ticket"] for q in state.get("queue",[]) if q["level"]==level}
        rows=[c for c in state["calls"] if c.get("ticket") in tickets
              and c.get("delivery") in ("pending","delivering") and c.get("retry_at",0)<=time.time()]
        # 先登记队员的分工，再由队长收尾。
        for row in sorted(rows,key=lambda c:c["actor"]==state["tasks"][c["task"]]["holder"]):
            key=dict(task=row["task"],id=row["id"])
            try:
                item=self.control("take_result",**key)
            except Refused:
                continue
            receipt=item["receipt"]
            try:
                callback(item)
                action="ack_result"
            except Exception as exc:
                errors.append(type(exc).__name__)
                action="defer_result"
            try:
                self.control(action,receipt=receipt,**key)
            except Refused:
                # 回调已经提交或撤权，旧代次不再具备领取条件。
                pass
        return errors


class Background:
    """挂在已启动的本机服务上。业务会话在有事件前不运行，重启时扫描持久化队列。"""
    def __init__(self,service,providers,on_result=None):
        self.service=service
        self.runner=Runner(service.board,service.pid,providers)
        self.on_result=on_result
        self.closed=False
        self.ready=threading.Event()
        self.errors=[]
        self.thread=threading.Thread(target=self._listen,name="AgentBoard-dispatch",daemon=True)

    def __enter__(self):
        self.thread.start()
        self.ready.wait()
        return self

    def __exit__(self,*args):
        with self.service.changed:
            self.closed=True
            self.service.changed.notify_all()
        self.thread.join()

    def _listen(self):
        last=-1
        while True:
            with self.service.changed:
                self.service.changed.wait_for(lambda:self.closed or self.service.revision!=last,timeout=30)
                if self.closed:
                    return
                last=self.service.revision
            rows=[]
            try:
                rows=self.runner.run_once()
                self.errors.extend(self.runner.errors)
            except Exception as exc:
                self.errors.append(type(exc).__name__)
            try:
                if self.on_result:
                    self.errors.extend(self.runner.deliver(self.on_result))
            except Exception as exc:
                self.errors.append(type(exc).__name__)
            finally:
                if self.runner.changed:
                    with self.service.changed:
                        self.service.revision+=1
                        if not rows and self.service.revision==last+1:
                            last=self.service.revision
                        self.service.changed.notify_all()
                self.ready.set()
