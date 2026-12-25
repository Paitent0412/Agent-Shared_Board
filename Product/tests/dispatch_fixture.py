"""浏览器回归只接离线函数，不会请求模型。"""
import sys
import time
import json
import threading
from pathlib import Path

assert sys.version_info[:3]==(3,14,6)
product=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(product/"src"))
from board import Board, member
from worker import Answer, Background
from server import Service

path=Path(sys.argv[1])
root=path/"project"
root.mkdir()
db=Board(path/"data")
cfg=json.loads((product/"config/调度样例.json").read_bytes())
db.register("demo",root,{a:member("Agent","仅本地",b["model"],"loopback",time.time()+600)
                         for a,b in cfg["actors"].items()},cap=1000000)
db.apply("demo","owner","configure",cfg,internal=True)
k=db.apply("demo","owner","create",dict(title="整数计算接力",criteria="确认结果为 92",
           needs=cfg["roles"]["计算员"],executors=["A","B"],independent=True))["task"]


def compute(work):
    if work.actor=="A":
        return Answer(str(17+6),0,{})
    assert work.checkpoint["next"]=="乘 4" and work.checkpoint["progress"]=="23"
    return Answer(str(int(work.checkpoint["progress"])*4),0,{})


def record(row):
    assert row["status"]=="已结算"
    fields=dict(task=k,epoch=row["epoch"])
    if row["actor"]=="A":
        db.apply("demo","A","checkpoint",dict(fields,progress=row["output"],next="乘 4"),
                 session=row["session"])
    else:
        db.apply("demo","B","submit",dict(fields,body=row["output"]),session=row["session"])


with Service(db,"demo") as service:
    threading.Thread(target=service.serve_forever,daemon=True).start()
    try:
        with Background(service,{("loopback",m):compute for m in cfg["models"]},record) as host:
            print(service.url+"/#"+service.issue("owner","viewer"),flush=True)
            sys.stdin.readline()
            assert not host.errors
    finally:
        service.shutdown()
state=db.snapshot("demo")
assert len(state["calls"])==2 and state["tasks"][k]["submission"]=="92"
assert state["tasks"][k]["state"]=="待审查"
