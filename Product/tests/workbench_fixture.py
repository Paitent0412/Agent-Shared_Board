"""仅供浏览器测试，隔离项目与服务，不请求外部模型。"""
import json
import sys
import threading
import time
from pathlib import Path

assert sys.version_info[:3] == (3, 14, 6)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from server import Board, Service, packed
from board import member

work = Path(sys.argv[1])
root = work / "project"
root.mkdir()
(root / "单位换算说明.md").write_text("以米记录长度", encoding="utf8")
board = Board(work / "data")
a, b, me = "agent-a", "agent-b", "owner"
members = {k: member("Agent", "本机测试", "样例 " + k[-1].upper(), "本地", time.time()+3600) for k in (a,b)}
board.register("ui",root,members,title="计量协议校对",cap=20_000_000)


def do(op, task=None, actor=me, **data):
    return board.apply("ui",actor,op,dict(task=task,**data),session="fixture-"+actor)


def task(title, actor=me, **fields):
    return do("create",title=title,executors=[actor],watchers=[a,b],**fields)["task"]


def submit(t, actor=me, epoch=1):
    do("submit",t,actor,epoch=epoch,body="已核对换算结果与字段定义，见成果文件。")


def message(t, sender, to, body, stage, **extra):
    mid=do("post",t,sender,to=to,body=body,**extra)["message"]
    for i in range(1,stage+1):
        do("receipt",t,to,id=mid,stage=i)
    return mid


for actor in (a,b):
    do("heartbeat",actor=actor)
done=task("整理源数据")
do("claim",done)
submit(done)
for action in ("review","accept"):
    do(action,done,frozen=board.snapshot("ui")["tasks"][done]["frozen"],reason="核对通过")
task("补充接口文档",depends=[done])
blocked=task("准备模拟测试环境")
do("claim",blocked)
do("block",blocked,epoch=1,reason="等待测试目录授权")
running=task("协议字段对齐",a)
do("claim",running,a)
do("propose",running,a,body="统一小数位数。")
test=task("换算回归样本",b,independent=True)
do("claim",test,b)
submit(test,b)
do("review",test,frozen=board.snapshot("ui")["tasks"][test]["frozen"],reason="六例通过")
t=task("核对单位换算",a,independent=True,depends=[done],criteria="1000 毫米必须换算为 1 米；两端字段名一致；六例样本全部通过。")
do("claim",t,a)
for text in ("以毫米记录长度。","单位统一为米，字段名 length_m。"):
    p=do("propose",t,a,body=text)
    do("approve",t,proposal=p["proposal"])
notices=board.snapshot("ui")["tasks"][t]["notices"]
for recipient,mid in notices.items():
    for stage in (1,2,3):
        do("receipt",t,recipient,id=mid,stage=stage)
epoch=do("claim",t,a)["epoch"]
do("file",t,a,path="单位换算说明.md",epoch=epoch,source="协议核对结果")
do("limit",t,value=20_000_000)
do("propose",t,a,body="冻结后不可裁决的备用方案")
submit(t,a,epoch)
m=message(t,a,me,"字段缺少单位，建议升到 v2。",2)
message(t,me,a,"同意，请按 v2 实现。",3,reply=m)
message(blocked,b,me,"缺少写入授权，无法继续。",1,question=True)
message(running,me,b,"请补充小数位数的说明。",3)
message(running,a,b,"协议字段已改，请同步。",3)
message(test,b,me,"六例样本已提交，请验收。",0)
board.invoke("ui",a,t,7_000_000,lambda:("ok",6_200_000,{}),"1","fixture")
for bound,key in ((25_000_000,"2"),(1_500_000,"3")):
    board.apply("ui",a,"reserve",dict(task=t,bound=bound,id=key),internal=True)
# 仅平移测试数据的显示时间，让六条消息分布在 45 分钟内。
with board.tx(True) as c:
    state,_=board.load(c,"ui",me)
    for msg,ago in zip(state["messages"],(61,60,40,32,25,17,11,3),strict=True):
        msg["at"]=time.time()-60*ago
    c.execute("UPDATE projects SET state=? WHERE pid=?", (packed(state),"ui"))
with Service(board,"ui") as server:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    print(json.dumps([server.url+"/#"+server.issue(k,"browser") for k in (me,a)]),flush=True)
    sys.stdin.readline()
    server.shutdown()
