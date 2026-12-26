"""仅监听回环地址。每个令牌绑定到单一项目、身份及进程会话。"""
import argparse
import json
import sqlite3
import os
import secrets
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from board import Board, OWNER, Refused, require, packed, digest
import bindings
from runtime import Runtime
from connectors import Connections

WEB = Path(__file__).resolve().parent/"web"


class Service(ThreadingHTTPServer):
    def __init__(self, board, pid, port=0, *, routes=None):
        self.board = board
        self.pid = pid
        self.runtime = Runtime(board, pid, routes, self.notify)
        self.connections = Connections(board,pid,self.runtime) if routes is None else None
        self.driving = set()
        self.keys = {}
        self.changed = threading.Condition()
        self.revision = 0
        super().__init__(("127.0.0.1",port), Handler)

    def notify(self):
        with self.changed:
            self.revision+=1
            self.changed.notify_all()

    def drive(self, task):
        # 离线演练仍可同步返回。实接不占用界面请求，以便用户按调用号取消进程。
        x=self.board.snapshot(self.pid,task=task)["exchanges"][task]
        if x["simulated"]:
            return self.runtime.resume(task)
        def run():
            try:
                self.runtime.resume(task)
            finally:
                with self.changed:
                    self.driving.discard(task)
                self.notify()
        with self.changed:
            if task not in self.driving:
                self.driving.add(task)
                threading.Thread(target=run,daemon=True).start()
        return "已启动，请在调用记录查看进度"

    def issue(self, actor, session):
        key = secrets.token_urlsafe(32)
        self.keys[key]=(actor,session,self.board.generation(self.pid,actor))
        return key

    def host_entry(self, session, data):
        # 用同一笔签发事务的代次绑定入口。并发重签不能让较早的入口重新生效。
        result=self.board.apply(self.pid,OWNER,"host_issue",data,session=session,internal=True)
        key=secrets.token_urlsafe(32)
        actor=result["actor"]
        stamp=(result["generation"],result["epoch"])
        with self.changed:
            for old,(who,_,generation) in list(self.keys.items()):
                if who==actor and isinstance(generation,tuple) and generation<stamp:
                    del self.keys[old]
            self.keys[key]=(actor,data["session"].strip(),stamp)
        return {"entry":self.url+"/#"+key}

    def open_folder(self):
        with self.board.tx() as c:
            _,root=self.board.load(c,self.pid,OWNER)
        folder=Path(root)
        require(folder.is_dir() and folder.resolve()==folder,"项目目录已移动或不可用")
        try:
            os.startfile(str(folder),"explore")
        except (OSError,AttributeError):
            raise Refused("无法打开资源管理器，请检查项目目录") from None
        return {"opened":True}

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self, obj, status=200, mime="application/json; charset=utf-8"):
        raw = obj if isinstance(obj,bytes) else packed(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Content-Type-Options","nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def dispatch(self):
        s = self.server
        try:
            require(self.headers.get("Host")==s.url[7:] and self.headers.get("Origin",s.url)==s.url,
                    "仅接受本机同源请求")
            route = urllib.parse.urlsplit(self.path)
            if self.command=="GET" and route.path in ("/","/app.js","/style.css"):
                file = route.path[1:] or "index.html"
                mime = {"index.html":"text/html","app.js":"text/javascript","style.css":"text/css"}[file]
                return self.send((WEB/file).read_bytes(),mime=mime+"; charset=utf-8")
            auth = self.headers.get("Authorization","")
            identity=s.keys.get(auth[7:])
            require(auth.startswith("Bearer ") and identity,"请使用启动器打开工作台")
            actor,session,generation = identity
            args = dict(urllib.parse.parse_qsl(route.query))
            require(args.get("project",s.pid)==s.pid,"跨项目请求被拒绝")
            if self.command=="GET" and route.path in ("/api/replay","/api/knowledge"):
                options = (dict(query=args.get("q",""),history=args.get("history")=="1")
                           if route.path=="/api/knowledge" else
                           dict(through=int(args["through"]) if "through" in args else None))
                return self.send(s.board.inspect(s.pid,actor,args.get("task"),generation=generation,**options))
            if self.command=="GET" and route.path=="/api/board":
                with s.changed:
                    if args.get("wait")==str(s.revision):
                        s.changed.wait(timeout=10)
                    rev=s.revision
                state=s.board.snapshot(s.pid,actor,int(args.get("after",0)),args.get("task"),generation=generation)
                if actor == OWNER:
                    s.runtime.decorate(state)
                    state["connections"]=s.connections.public() if s.connections else []
                return self.send(dict(state,revision=rev))
            require(self.command=="POST","接口不存在")
            size=int(self.headers.get("Content-Length","0"))
            require(0<size<=128000 and self.headers.get_content_type()=="application/json","只接受小型 JSON")
            # 读完已鉴权且限长的请求体再拒绝错误路径，避免 Windows 关闭时丢失错误响应。
            raw = self.rfile.read(size)
            body = json.loads(raw)
            require(body.get("project",s.pid)==s.pid,"跨项目请求被拒绝")
            if route.path=="/api/folder":
                require(actor==OWNER and not set(body)-{"project"},"仅负责人可打开本项目目录")
                return self.send(s.open_folder())
            if route.path=="/api/entry":
                require(actor==OWNER,"仅负责人可签发入口")
                result=s.host_entry(session,body)
            elif route.path=="/api/runtime":
                require(actor==OWNER,"仅负责人可管理运行配置与派发")
                action, data, rid = body["action"], body["data"], body["rid"]
                require(isinstance(rid,str) and rid.strip(), "缺少请求编号")
                if action=="add_route":
                    require(s.connections,"当前宿主不允许配置")
                    try:
                        result=s.connections.add(data)
                    except Refused:
                        raise
                    except (ValueError,OSError):
                        raise Refused("未找到获准程序或无法保存配置，请核对宿主路径") from None
                elif action=="cancel_call":
                    result=s.runtime.cancel(data["task"],data["id"])
                elif action=="account":
                    require(set(data)=={"task","id","actual","evidence","outcome"} and
                            data["task"] in s.board.snapshot(s.pid)["exchanges"],"请核对原始双身份回执")
                    with s.changed:
                        require(data["task"] not in s.driving,"请求仍在处理，请先等待或取消")
                    result=s.board.apply(s.pid,actor,"reconcile",data,rid,session=session,internal=True)
                elif action in bindings.ACTIONS:
                    result=s.runtime.configure(action,data,rid,session)
                else:
                    require(action in ("exchange_create","continue"), "未知运行操作")
                    if action=="exchange_create":
                        result=s.runtime.begin(data,rid,session)
                    else:
                        result=dict(task=data["task"])
                    result["status"]=s.drive(result["task"])
            else:
                require(route.path=="/api/cmd","接口不存在")
                result=s.board.apply(s.pid,actor,body["action"],body.get("data",{}),
                                     body["rid"],session=session,generation=generation)
            if route.path=="/api/entry" or body["action"]!="heartbeat":
                with s.changed:
                    s.revision+=1
                    s.changed.notify_all()
            self.send(result)
        except Refused as exc:
            self.send({"error":str(exc)},409)
        except (ValueError,KeyError,TypeError,AttributeError,IndexError):
            self.send({"error":"请求格式无效"},400)
        except (ConnectionError,TimeoutError):
            return

    do_GET = dispatch
    do_POST = dispatch


def open_project(board,root):
    """还原后的项目编号沿用原编号，按恢复映射查找。"""
    root=Path(root).resolve(strict=True)
    key=os.path.normcase(str(root))
    pid=digest(key)[:20]
    with board.tx() as db:
        rows=db.execute("SELECT pid,root FROM projects").fetchall()
    for row in rows:
        if os.path.normcase(row["root"])==key:
            return row["pid"]
    require(not any(row["pid"]==pid for row in rows),"旧项目已映射到其他目录，请检查还原清单")
    return board.register(pid,root)


def check_local_data(data):
    """个人安装不读取已配置节点的项目，连已撤销节点也保留原形态。"""
    db=Path(data).resolve()/"db/board.sqlite3"
    if db.exists():
        conn=sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)
        try:
            for state, in conn.execute("SELECT state FROM projects"):
                require(not json.loads(state).get("network",{}).get("nodes"),"请选择独立的个人版数据目录")
        finally:
            conn.close()


def main():
    p=argparse.ArgumentParser(description="本机单用户 Agent 共享留言板")
    p.add_argument("--root",type=Path,help="受管项目根目录")
    p.add_argument("--data",type=Path,default=Path(os.environ.get("LOCALAPPDATA",Path.home()))/"AgentBoard")
    p.add_argument("--port",type=int,default=0)
    p.add_argument("--no-browser",action="store_true")
    p.add_argument("--check",action="store_true",help="检查 Python 和目录选择器或指定项目，不启动服务")
    args=p.parse_args()
    version=sys.version.split()[0]
    if sys.version_info[:3]!=(3,14,6):
        warning=f"当前 Python {version}，已验证版本为 3.14.6。可为启动器指定 AGENTBOARD_PYTHON。"
        if args.check:
            p.error(warning)
        print(warning,file=sys.stderr)
    if args.check:
        print(f"Python {version} / SQLite {sqlite3.sqlite_version}")
    if not args.root:
        try:
            from tkinter import Tk, TclError, filedialog
        except ImportError:
            p.error("缺少 Tk 目录选择器，请安装含 Tk 的 Python 或用 --root 指定项目目录")
        try:
            app=Tk()
        except TclError:
            p.error("Tk 目录选择器初始化失败，请检查安装或用 --root 指定项目目录")
        try:
            app.withdraw()
            if args.check:
                print("Tk",app.tk.call("info","patchlevel"))
                return
            selection=filedialog.askdirectory(title="选择受管项目根目录",mustexist=True)
        finally:
            app.destroy()
        if not selection:
            return
        args.root=Path(selection)
    if not args.root.is_dir() or not os.access(args.root,os.R_OK | os.W_OK):
        p.error("项目目录不存在或不可读写，请重新选择")
    root=args.root.resolve(strict=True)
    if args.check:
        print("项目目录检查通过")
        return
    if any(x.name.casefold()=="workflow" for x in args.data.resolve().parents) or args.data.name.casefold()=="workflow":
        p.error("正式数据目录必须独立于 Workflow")
    if args.data.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        p.error("数据库不能放入产品源码目录")
    if not Path(__file__).with_name("lan.py").exists():
        check_local_data(args.data)
    board=Board(args.data)
    pid=open_project(board,root)
    with Service(board,pid,args.port) as service:
        url=service.url+"/#"+service.issue(OWNER,secrets.token_hex(8))
        if args.no_browser:
            print(url,flush=True)
        else:
            webbrowser.open(url)
        print("项目编号",pid,"工作台仅在本机运行。按 Ctrl+C 停止。",flush=True)
        try:
            service.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__=="__main__":
    main()
