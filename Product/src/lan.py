"""独立的双向 TLS 节点服务和命令行客户端。所有管理命令仅在中心本地执行。"""
import argparse
import base64
import http.client
import ipaddress
import json
import ssl
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from board import Board, Refused, require, packed
from nodes import Hub, LIMIT, checksum, publish, safe_path

MAX_REQUEST = 3*1024*1024


def address(value):
    ip=ipaddress.IPv4Address(value)
    require(ip.is_loopback or any(ip in ipaddress.ip_network(net) for net in
            ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")),"仅允许指定的内网或回环地址")
    return str(ip)


def context(folder,server):
    folder=Path(folder)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_3
    ctx.verify_mode=ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile=folder/"ca.pem")
    ctx.load_cert_chain(folder/"cert.pem",folder/"key.pem")
    return ctx


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        try:
            n=int(self.headers.get("Content-Length","0"))
            require(0<n<=MAX_REQUEST and self.headers.get_content_type()=="application/json","请求不合规")
            obj=json.loads(self.rfile.read(n))
            require(isinstance(obj,dict),"请求无效")
            pin=checksum(self.connection.getpeercert(binary_form=True))
            require(self.path in ("/v1/sync","/v1/fetch","/v1/submit"),"节点接口不存在")
            output=self.server.hub.remote(pin,self.path[4:],obj)
            status=200
        except (ValueError,TypeError,Refused):
            status,output=409,{"error":"请求被拒，请核对中心审计"}
        raw=packed(output).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Gateway(ThreadingHTTPServer):
    def __init__(self,hub,host,port,identity):
        self.hub=hub
        self.ctx=context(identity,True)
        super().__init__((address(host),port),Handler)

    def verify_request(self,request,client_address):
        try:
            address(client_address[0])
            return True
        except (ValueError,Refused):
            return False

    def service_actions(self):
        # 清理到期租约。中心没有挂载工作台或工作线程，不能自动触发重派。
        if time.monotonic()>=getattr(self,"next_check",0):
            self.next_check=time.monotonic()+2
            self.hub.admin("sweep")

    def finish_request(self,request,client_address):
        request.settimeout(10)
        try:
            with self.ctx.wrap_socket(request,server_side=True) as tls:
                super().finish_request(tls,client_address)
        except (ssl.SSLError,ConnectionError,TimeoutError):
            return


def request(host,port,identity,op,data):
    conn=http.client.HTTPSConnection(address(host),port,context=context(identity,False),timeout=15)
    try:
        conn.request("POST","/v1/"+op,packed(data).encode(),{"Content-Type":"application/json"})
        response=conn.getresponse()
        raw=response.read(MAX_REQUEST+1)
        require(response.status==200 and len(raw)<=MAX_REQUEST,"中心拒绝或响应超限")
        result=json.loads(raw)
        if op=="fetch":
            body=base64.b64decode(result["content"],validate=True)
            require(checksum(body)==result["sha256"] and len(body)<=LIMIT,"输入校验不符")
        return result
    finally:
        conn.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=["serve","admin","client","fingerprint"])
    p.add_argument("--data",type=Path)
    p.add_argument("--project")
    p.add_argument("--host",default="127.0.0.1")
    p.add_argument("--port",type=int,default=9443)
    p.add_argument("--identity",type=Path)
    p.add_argument("--workspace",type=Path)
    p.add_argument("--request",type=Path,help="请求 JSON，未指定时从标准输入读取")
    a=p.parse_args()
    if a.mode=="fingerprint":
        require(a.identity,"缺少证书目录")
        print(checksum(ssl.PEM_cert_to_DER_cert((a.identity/"cert.pem").read_text("ascii"))))
        return
    require(a.project,"需要项目编号")
    if a.mode!="admin":
        require(a.identity,"缺少证书目录")
    if a.mode in ("serve","admin"):
        require(a.data and (a.data/"db/board.sqlite3").is_file(),"请指定中心数据目录")
        hub=Hub(Board(a.data),a.project)
        if a.mode=="serve":
            hub.admin("sweep")
            with Gateway(hub,a.host,a.port,a.identity) as gateway:
                print(gateway.server_port,flush=True)
                gateway.serve_forever()
            return
    data=json.loads(a.request.read_text("utf-8-sig") if a.request else sys.stdin.buffer.read())
    op=data.pop("action")
    if a.mode=="admin":
        result=hub.admin(op,**data)
    else:
        data["project"]=a.project
        if op=="submit" and a.workspace:
            path=safe_path(a.workspace,data["path"])
            require(path.is_file() and path.stat().st_size<=LIMIT and path.stat().st_nlink==1,"本地成果不合规")
            raw=path.read_bytes()
            data.update(content=base64.b64encode(raw).decode(),sha256=checksum(raw))
        result=request(a.host,a.port,a.identity,op,data)
        if op=="fetch" and a.workspace:
            publish(a.workspace,result["input"],base64.b64decode(result.pop("content"),validate=True))
    print(packed(result),flush=True)


if __name__=="__main__":
    try:
        main()
    except (Refused,OSError,KeyError,ValueError,TypeError,http.client.HTTPException) as exc:
        sys.exit(str(exc) if isinstance(exc,Refused) else "配置、文件或连接无效")
