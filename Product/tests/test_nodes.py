"""全部在本机。证书、客户端工作目录和中心库随临时目录销毁。"""
import base64
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

SRC=Path(__file__).resolve().parents[1]/"src"
sys.path.insert(0,str(SRC))
from board import Board, Refused, member
from lan import Gateway, request, address
from nodes import Hub, checksum

SOURCE="Workflow/输入.txt"
OUT="answer.txt"


def issue(root):
    (root/"fixture.cnf").write_text("[req]\ndistinguished_name=dn\n[dn]\n","ascii")
    def run(*args):
        result=subprocess.run(["openssl",*args],cwd=root,env=dict(os.environ,OPENSSL_CONF="fixture.cnf"),
                              capture_output=True,timeout=30)
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors="replace")[-500:])
    run("req","-new","-x509","-newkey","ec","-pkeyopt","ec_paramgen_curve:P-256",
        "-nodes","-days","1","-subj","/CN=fixture","-addext","basicConstraints=critical,CA:TRUE",
        "-addext","keyUsage=critical,keyCertSign,cRLSign","-keyout","ca.key","-out","ca.pem")
    pins={}
    for name in ("center","A","B","other"):
        folder=root/name
        folder.mkdir()
        (folder/"ca.pem").write_bytes((root/"ca.pem").read_bytes())
        ext="basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage="
        ext+="serverAuth\nsubjectAltName=IP:127.0.0.1" if name=="center" else "clientAuth"
        (folder/"ext").write_text(ext,"ascii")
        run("req","-new","-newkey","ec","-pkeyopt","ec_paramgen_curve:P-256","-nodes",
            "-subj","/CN="+name,"-keyout",name+"/key.pem","-out",name+"/req")
        run("x509","-req","-in",name+"/req","-CA","ca.pem","-CAkey","ca.key","-CAcreateserial",
            "-days","1","-extfile",name+"/ext","-out",name+"/cert.pem")
        pins[name]=checksum(ssl.PEM_cert_to_DER_cert((folder/"cert.pem").read_text("ascii")))
    return pins


class Nodes(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.root=self.base/"root"
        (self.root/"Workflow").mkdir(parents=True)
        (self.root/SOURCE).write_bytes(b"6+4")
        self.db=Board(self.base/"data")
        self.db.register("p",self.root,{w:member(grant="U05") for w in "ABR"})
        self.h=Hub(self.db,"p")
        self.pins={w:checksum(w.encode()) for w in "AB"}
        self.parent=self.create()
        self.keys=[self.create(self.parent) for _ in range(2)]
        self.k=self.keys[0]

    def create(self,parent=None):
        return self.db.apply("p","owner","create",dict(title="fixture",parent=parent,
            executors=list("AB") if parent else ["owner"],reviewer="R",independent=True))["task"]

    def grant(self,w,**changes):
        rules=[dict(task=k,input=SOURCE,sha256=checksum(b"6+4"),output=OUT,software=["math"],
                    compute=2,tools=["sum"],data="sample") for k in self.keys]
        cfg=dict(fingerprint=self.pins[w],actor=w,software=["math"],compute=3,
                 tools=["sum"],data=["sample"],timeout=15,seconds=180,files=rules)
        return self.h.admin("grant",node=w,**dict(cfg,**changes))

    def remote(self,w,op,**d):
        return self.h.remote(self.pins[w],op,dict(dict(project="p",session=w+"1"),**d))

    def sync(self,w,**d):
        return self.remote(w,"sync",**dict(dict(software=["math"],compute=2),**d))

    def assign(self,w,k=None):
        job=self.h.admin("assign",task=k or self.k,node=w,seconds=60)
        return {x:job[x] for x in ("task","epoch","code","session")}

    def submit(self,w,job,**d):
        args=dict(job,path=OUT,body="10",content=base64.b64encode(b"10").decode(),
                  input_sha256=checksum(b"6+4"),sha256=checksum(b"10"))
        return self.remote(w,"submit",**dict(args,**d))

    def accept(self,key,f):
        for action in ("review","accept"):
            self.db.apply("p","R",action,dict(task=key,frozen=f,reason="fixture"),session="r")

    def test_grant_intersection_and_no_local_bypass(self):
        self.grant("A")
        self.assertRaises(Refused,self.assign,"A")
        for report in [dict(compute=1),dict(software=[])]:
            self.sync("A",**report)
            self.assertRaises(Refused,self.assign,"A")
        self.grant("B",tools=[])
        self.sync("B")
        self.assertRaises(Refused,self.assign,"B")
        self.sync("A")
        job=self.assign("A")
        self.assertRaises(Refused,self.remote,"A","fetch",**job,project="q")
        self.assertRaises(Refused,self.db.apply,"p","A","submit",dict(task=self.k,epoch=job["epoch"],body="x"))
        self.assertNotIn("network",self.db.snapshot("p","A"))
        self.assertRaises(Refused,self.h.admin,"assign",node="A",task=self.parent,seconds=10)
        self.assertRaises(Refused,address,"0.0.0.0")

    def test_member_and_identity_boundary(self):
        self.h.admin("member",actor="helper",grant="单用户备用终端",seconds=600)
        self.assertIn("helper",self.db.snapshot("p")["members"])
        self.assertRaises(Refused,self.h.admin,"member",actor="owner",grant="fixture",seconds=10)
        self.assertRaises(Refused,self.grant,"A",actor="owner")
        self.grant("A")
        self.assertRaises(Refused,self.grant,"B",fingerprint=self.pins["A"])
        self.assertRaises(Refused,self.remote,"A","sync",project="other")
        self.assertRaises(Refused,self.sync,"A",session="UNKNOWN")
        self.sync("A")
        job=self.assign("A")
        self.assertRaises(Refused,self.sync,"A",session="other")
        self.assertRaises(Refused,self.remote,"B","fetch",**job)
        self.assertNotIn("network",self.db.snapshot("p"))

    def test_denied_data_and_corruption(self):
        self.grant("A",data=[])
        self.sync("A")
        self.assertRaises(Refused,self.assign,"A")
        self.grant("B")
        self.sync("B")
        job=self.assign("B")
        for path in ("../secret","Workflow/other.txt","C:/x","Workflow/../输入.txt"):
            self.assertRaises(Refused,self.remote,"B","fetch",**job,path=path)
            self.assertRaises(Refused,self.submit,"B",job,path=path)
        self.assertRaises(Refused,self.submit,"B",job,sha256="0"*64)
        self.assertRaises(Refused,self.submit,"B",job,input_sha256="0"*64)
        (self.root/SOURCE).write_bytes(b"changed")
        self.assertRaises(Refused,self.remote,"B","fetch",**job)
        self.assertRaises(Refused,self.submit,"B",job)
        self.assertFalse(self.db.snapshot("p")["files"])
        self.assertFalse((self.root/"Workflow/节点成果").exists())
        print(json.dumps(dict(negative=[v["reason"] for v in self.h.admin("status")["denied"]],
                              registered=0),ensure_ascii=False))

    def test_expiry_cannot_be_renewed_by_late_sync(self):
        self.grant("A",timeout=5)
        self.sync("A")
        job=self.assign("A")
        with patch("time.time",return_value=time.time()+6):
            self.assertRaises(Refused,self.submit,"A",job)
            self.assertFalse(self.sync("A")["jobs"])
            replacement=self.assign("A")
            self.assertGreater(replacement["epoch"],job["epoch"])
            self.assertRaises(Refused,self.submit,"A",job)

    def test_revoke_paused_and_race(self):
        for w in "AB":
            self.grant(w)
            self.sync(w)
        def attempt(w):
            try:
                return w,self.assign(w)
            except Refused:
                return None
        with ThreadPoolExecutor(2) as workers:
            (who,job),=filter(None,workers.map(attempt,"AB"))
        self.db.apply("p","owner","pause",dict(value=True))
        self.h.admin("revoke",node=who)
        self.db.apply("p","owner","pause",dict(value=False))
        self.assertRaises(Refused,self.sync,who)
        self.assertRaises(Refused,self.remote,who,"fetch",**job)
        self.assertRaises(Refused,self.submit,who,job)
        self.assertRaises(Refused,self.assign,who)
        self.assertGreater(self.assign("B" if who=="A" else "A")["epoch"],job["epoch"])

    def test_decision_change_and_duplicate_submit(self):
        self.grant("A")
        self.sync("A")
        first=self.assign("A")
        x=self.submit("A",first)
        self.assertEqual(self.submit("A",first),x)
        self.assertRaises(Refused,self.submit,"A",first,body="11")
        self.assertEqual(len(self.db.snapshot("p")["files"]),1)
        job=self.assign("A",self.keys[1])
        p=self.db.apply("p","owner","propose",dict(task=job["task"],body="new"))
        self.db.apply("p","owner","approve",dict(task=job["task"],**p))
        self.assertRaises(Refused,self.submit,"A",job)

    def test_loopback_clients_and_restart(self):
        self.pins=issue(self.base)
        self.grant("A",timeout=3)
        self.grant("B")
        events=[]
        def start():
            serv=Gateway(Hub(Board(self.db.home),"p"),"127.0.0.1",0,self.base/"center")
            threading.Thread(target=serv.serve_forever,daemon=True).start()
            self.addCleanup(serv.server_close)
            self.addCleanup(serv.shutdown)
            return serv
        server=start()
        with self.assertRaises((ssl.SSLError,ConnectionError)):
            request("127.0.0.1",server.server_port,self.base/"center","sync",{})
        def client(w,action,ok=True,**data):
            folder=self.base/w
            obj=dict(dict(action=action,session=w+"1"),**data)
            proc=subprocess.Popen([sys.executable,"-B","-X","utf8",str(SRC/"lan.py"),"client",
                "--project","p","--identity",str(folder),"--port",str(server.server_port),
                "--workspace",str(folder/"work"/str(data.get("task","sync")))],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=folder)
            out,err=proc.communicate(json.dumps(obj).encode(),timeout=15)
            events.append(dict(seq=len(events)+1,at=time.time(),node=w,op=action,pid=proc.pid,exit=proc.returncode))
            self.assertEqual(proc.returncode==0,ok,err.decode("utf8"))
            return json.loads(out) if ok else {}
        def sync(w):
            return client(w,"sync",software=["math"],compute=3)
        def output(job):
            return dict(job,body="10",path=OUT,input_sha256=checksum(b"6+4"),
                        content="MTA=",sha256=checksum(b"10"))
        client("other","sync",False)
        sync("A")
        j=self.assign("A")
        def fetch(w,job):
            work=self.base/w/"work"/job["task"]
            work.mkdir(parents=True)
            meta=client(w,"fetch",**job)
            self.assertEqual(meta["sha256"],checksum(b"6+4"))
            self.assertEqual((work/SOURCE).read_bytes(),b"6+4")
            (work/OUT).write_bytes(b"10")
        fetch("A",j)
        self.accept(self.k,client("A","submit",**output(j))["frozen"])
        sync("A")
        old=self.assign("A",self.keys[1])
        fetch("A",old)
        server.shutdown()
        server.server_close()
        client("A","sync",False)
        time.sleep(3.1)
        server=start()
        sync("B")
        new=self.assign("B",self.keys[1])
        self.assertGreater(new["epoch"],old["epoch"])
        fetch("B",new)
        x=client("B","submit",**output(new))
        self.assertEqual(x,client("B","submit",**output(new)))
        self.assertEqual(sync("B")["receipts"],[x])
        self.assertFalse(sync("A")["jobs"])
        client("A","submit",False,**output(old))
        self.h.admin("revoke",node="A")
        client("A","fetch",False,**old)
        self.accept(self.keys[1],x["frozen"])
        ep=self.db.apply("p","owner","claim",dict(task=self.parent))["epoch"]
        rows=self.db.snapshot("p")["files"]
        self.assertEqual([r["author"] for r in rows],["A","B"])
        total=sum(int((self.root/r["path"]).read_bytes()) for r in rows)
        self.assertEqual(total,20)
        f=self.db.apply("p","owner","submit",dict(task=self.parent,epoch=ep,body=str(total)))["frozen"]
        self.accept(self.parent,f)
        status=self.h.admin("status")
        self.assertFalse(status["jobs"])
        print(json.dumps(dict(mode="本机回环",clients=events,audit=status["audit"],
             denied=[v["reason"] for v in status["denied"]],files=rows,parent=f,total=total),ensure_ascii=False))
