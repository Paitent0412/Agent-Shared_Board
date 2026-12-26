"""离线 CLI 进程及本机 HTTP 测试，绝不读取日常账户。"""
from dataclasses import replace
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from connectors import ChatAPI,CodeBuddy,Connections,executable_hash
from worker import Work
from adapter import Fault
from runtime import Runtime
from board import Board,Refused


def fixture():
    return Work("r","T001","test","A","model","cli","session",1,("提问",),None,None,10,(),
                ("input","thread"),(dict(input='资料 & 未执行 "参数"',message=None,decision=None),))


class ProcessTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)/"path with 空格"
        self.folder.mkdir()
        self.stub=self.folder/"cli.py"
        self.stub.write_text("""
import json,os,sys,time
from pathlib import Path
if '--version' in sys.argv:
    print('1.2.3')
    sys.exit()
if '--help' in sys.argv:
    print('interactive only')
    sys.exit()
assert not any('资料' in arg for arg in sys.argv)
assert '资料' in sys.stdin.buffer.read().decode()
assert 'AGENTBOARD_TEST_KEY' not in os.environ
mode=sys.argv[sys.argv.index('--model')+1]
if mode=='wait': time.sleep(15)
if mode=='auth':
    print('login required',file=sys.stderr)
    sys.exit(1)
if mode=='authjson':
    print(json.dumps(dict(type='result',subtype='error',is_error=True,result='login required')))
    sys.exit()
if mode=='broken':
    print('garbled')
    sys.exit()
print(json.dumps(dict(type='result',subtype='success',is_error=False,result=Path.cwd().name,session_id='test')))
""",encoding="utf8")
        with patch("connectors.cli_program",return_value=(Path(sys.executable),self.stub)):
            self.cli=CodeBuddy(self.stub,self.folder,5)

    def test_cli_errors_and_isolation(self):
        self.assertRaises(FileNotFoundError,CodeBuddy,self.folder/"missing.cmd",self.folder,5)
        self.assertEqual(self.cli.inspect(),"interactive")
        with patch.dict(os.environ,AGENTBOARD_TEST_KEY="do-not-inherit"):
            a=self.cli(fixture())
            b=self.cli(replace(fixture(),actor="B",call="next"))
        self.assertNotEqual(a.output,b.output)
        self.assertFalse((self.folder/a.output).exists())
        for mode,reason in (("auth","凭据"),("authjson","凭据"),("broken","格式")):
            with self.assertRaisesRegex(Fault,reason):
                self.cli(replace(fixture(),model=mode))
        self.stub.write_text("changed")
        self.assertEqual(self.cli.check(),"path")

    def test_timeout_cancel_own_call(self):
        self.cli.timeout=.25
        with self.assertRaisesRegex(Fault,"超时"):
            self.cli(replace(fixture(),model="wait"))
        self.cli.timeout=5
        with ThreadPoolExecutor(2) as pool:
            slow=pool.submit(self.cli,replace(fixture(),model="wait"))
            for _ in range(100):
                if self.cli.running:break
                time.sleep(.01)
            self.assertFalse(self.cli.cancel("other"))
            self.assertTrue(self.cli.cancel("test"))
            with self.assertRaisesRegex(Fault,"取消"):
                slow.result()
            self.assertTrue(self.cli(replace(fixture(),call="next")).output)
        self.assertEqual(self.cli.running,{})


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.hits=[]
        case=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.hits.append((body,self.headers.get("Authorization")))
                if case.mode=="timeout":
                    time.sleep(.3)
                    return
                self.send_response(case.mode if type(case.mode) is int else 200)
                if case.mode==302:self.send_header("Location","http://127.0.0.1:1/other")
                self.end_headers()
                if type(case.mode) is int:return
                base=dict(id="receipt-a",model="reply")
                usage=dict(prompt_tokens=1,completion_tokens=2,total_tokens=3)
                if case.mode!="unknown":usage["cost_micros"]=5
                if body["stream"]:
                    for part,reason in [("答",None),("复","stop")]:
                        chunk=dict(base,choices=[dict(index=0,delta=dict(content=part),finish_reason=reason)])
                        self.wfile.write(("data: "+json.dumps(chunk)+"\n\n").encode())
                    self.wfile.write(("data: "+json.dumps(dict(base,choices=[],usage=usage))+"\n\n").encode())
                    if case.mode!="partial":self.wfile.write(b"data: [DONE]\n\n")
                else:
                    choice=dict(index=0,message=dict(content="答复",role="assistant"),finish_reason="stop")
                    self.wfile.write(json.dumps(dict(base,choices=[choice],usage=usage)).encode())
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        threading.Thread(target=server.serve_forever,args=(.02,),daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.target=f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
        self.mode="ok"

    def test_receipt_stream_unknown(self):
        for stream in (True,False):
            route=ChatAPI(self.target,"none",2,stream,"receipt")
            answer=route(fixture())
            self.assertEqual(answer.output,"答复")
            self.assertEqual(answer.usage["tokens"],3)
            self.assertEqual(answer.actual,5)
            self.assertEqual(answer.metadata["observed"],"reply")
        self.mode="unknown"
        self.assertIsNone(route(fixture()).actual)

    def test_no_redirect_retry_or_partial_output(self):
        route=ChatAPI(self.target,"AGENTBOARD_FAKE_TOKEN",.12,True,"receipt")
        self.assertEqual(route.check(),"credential")
        with patch.dict(os.environ,AGENTBOARD_FAKE_TOKEN="fixture-key"):
            for mode,word in [(302,"转发"),(401,"凭据"),(429,"限流"),("partial","中断"),("timeout","超时")]:
                self.mode=mode
                with self.assertRaisesRegex(Fault,word):
                    route(fixture())
        self.assertEqual(len(self.hits),5)
        self.assertTrue(all(auth=="Bearer fixture-key" for _,auth in self.hits))

    def test_destination_pin_and_persistence(self):
        for bad in ("http://example.org/v1/chat/completions","https://a:b@example.org/v1/chat/completions",
                    self.target+"?secret=123"):
            self.assertRaises(Refused,ChatAPI,bad,"none",5,False,"receipt")
        with tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"]) as folder:
            db=Board(Path(folder)/"db-test")
            rule=dict(kind="API",target=self.target,models=[],credential="AGENTBOARD_FAKE_TOKEN",bound=6)
            (db.home/"config/connections.json").write_text(json.dumps(dict(local=rule)))
            runtime=Runtime(db,"p")
            store=Connections(db,"p",runtime)
            public=store.public()[0]
            data=dict(public,model="manual",timeout=2,stream=False)
            for changes in (dict(target=self.target.replace("127.0.0.1","localhost")),dict(credential="none"),dict(bound=7),dict(bound=0)):
                self.assertRaises(Refused,store.add,dict(data,**changes))
            with patch.dict(os.environ,AGENTBOARD_FAKE_TOKEN="fixture-key"):
                route=store.add(data)["route"]
                self.assertNotIn("fixture-key",store.path.read_text())
            self.assertIn(route,Connections(db,"p",Runtime(db,"p")).runtime.specs)
            self.assertEqual(self.hits,[])
