"""本机运行程序客户端。令牌从受信宿主直接传入，不写入文件。"""
import json
import time
import uuid
from urllib.request import build_opener, ProxyHandler, Request, HTTPRedirectHandler
from urllib.parse import urlsplit
from urllib.error import HTTPError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


class Client:
    def __init__(self, url, token):
        u = urlsplit(url)
        if u.scheme!="http" or u.hostname!="127.0.0.1" or not u.port:
            raise ValueError("只接受本机端点")
        self.url=url
        self._token=token
        self.http=build_opener(ProxyHandler({}),NoRedirect())

    def request(self, path, data=None):
        req=Request(self.url+"/api/"+path, data=json.dumps(data).encode() if data else None,
                    headers={"Authorization":"Bearer "+self._token,"Content-Type":"application/json"})
        try:
            with self.http.open(req,timeout=15) as response:
                return json.load(response)
        except HTTPError as err:
            with err:
                message = json.load(err)["error"]
            raise ValueError(message) from None

    def send(self,action,task=None,*,request_id=None,**fields):
        if task:
            fields["task"]=task
        return self.request("cmd",dict(action=action,data=fields,rid=request_id or uuid.uuid4().hex))

    def read(self,after=0):
        return self.request(f"board?after={after}")

    def until(self, select, timeout=600):
        deadline=time.monotonic()+timeout
        state=self.read()
        while time.monotonic()<deadline:
            result=select(state)
            if result:
                return result
            state=self.request("board?wait="+str(state["revision"]))
        raise TimeoutError("等待留言或决定超时")
