"""使用隔离回环服务检查在线身份、阶段编号和最小维护权限。"""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from server import Service
from board import Board
from client import Client


class Portal(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.root=self.base/"项目 A"
        self.root.mkdir()
        self.db=Board(self.base/"data")
        self.db.register("p",self.root)
        self.service=Service(self.db,"p")
        threading.Thread(target=self.service.serve_forever,args=(.04,),daemon=True).start()
        self.addCleanup(self.service.server_close)
        self.addCleanup(self.service.shutdown)
        self.owner=Client(self.service.url,self.service.issue("owner","boss"))

    def enroll(self,name="editor",**fields):
        data=dict(actor=name,model="local",adapter="fixture",grant="scope",seconds=3600,
                  rights=["create","knowledge"],brief="整理公开条目")
        return self.owner.send("host_save",**dict(data,**fields))["epoch"]

    def issue(self,epoch,actor="editor"):
        item=self.owner.request("entry",dict(actor=actor,session="actual-"+actor,epoch=epoch))
        url,key=item["entry"].split("/#")
        self.assertEqual(url,self.service.url)
        self.assertNotIn(key,str(self.owner.read()))
        with self.db.tx() as c:
            for table in ("projects","receipts","events"):
                for row in c.execute("SELECT * FROM "+table):
                    self.assertNotIn(key,str(dict(row)))
        return Client.from_entry(item["entry"])

    def test_entry_requires_local_origin_and_no_query(self):
        for bad in ("http://example.org:99/#key","http://127.0.0.1:90/?k=1#key",
                    "http://127.0.0.1:80/","http://name@127.0.0.1:80/#key"):
            self.assertRaises(ValueError,Client.from_entry,bad)

    def test_issue_rotation_expiry_and_revoke(self):
        epoch=self.enroll()
        agent=self.issue(epoch)
        self.assertRaises(ValueError,self.issue,epoch)
        agent.send("heartbeat")
        self.assertIn("editor",self.owner.read()["online"])
        self.assertNotIn("hosts",agent.read())
        self.assertEqual(agent.read()["instruction"],"整理公开条目")
        for op in ("host_revoke","host_save","host_issue"):
            self.assertRaises(ValueError,agent.send,op,actor="editor",epoch=2)
        self.assertRaises(ValueError,agent.request,"entry",dict(actor="editor",epoch=2,session="user"))
        with patch("time.time",return_value=time.time()+36):
            self.assertNotIn("editor",self.owner.read()["online"])
        current=self.issue(2)
        self.assertRaises(ValueError,agent.read)
        self.assertRaises(ValueError,current.request,"entry",{"project":"outside"})
        with patch("time.time",return_value=time.time()+4000):
            self.assertRaises(ValueError,current.read)
        current.send("heartbeat")
        self.owner.send("host_revoke",actor="editor",epoch=3)
        self.assertNotIn("editor",self.owner.read()["online"])
        self.assertRaises(ValueError,current.read)
        self.assertRaises(ValueError,self.issue,4)
        renewed=self.issue(self.enroll(epoch=4,rights=[]))
        self.assertRaises(ValueError,current.send,"heartbeat")
        self.assertRaises(ValueError,renewed.send,"create",title="denied")

    def test_identity_and_scope(self):
        for name in ("owner","OWNER","constructor","a/b",""):
            self.assertRaises(ValueError,self.enroll,name)
        self.assertRaises(ValueError,self.enroll,rights=["approve"])
        self.assertRaises(ValueError,self.enroll,seconds=True)
        agent=self.issue(self.enroll())
        self.assertRaises(ValueError,self.enroll)
        other=self.issue(self.enroll("observer",rights=[]),"observer")
        self.assertNotIn("整理公开条目",str(other.read()))
        self.assertRaises(ValueError,other.send,"create",title="x")
        hidden=self.owner.send("create",title="private",phase=True)["task"]
        self.assertRaises(ValueError,agent.send,"create",title="x",parent=hidden)
        for key in ("reviewer","decider","needs","resources","watchers"):
            self.assertRaises(ValueError,agent.send,"create",title="x",**{key:"editor"})
        self.assertRaises(ValueError,agent.send,"limit",value=99)
        self.assertRaises(ValueError,agent.send,"host_issue",actor="owner")
        self.assertRaises(ValueError,agent.request,"folder",dict(project="p"))

    def test_stage_numbering_idempotency_and_acceptance(self):
        agent=self.issue(self.enroll())
        o=self.owner
        old=o.send("create",title="ordinary")["task"]
        stage=agent.send("create",title="milestone",phase=True,request_id="one")["task"]
        self.assertEqual(stage,agent.send("create",title="milestone",phase=True,request_id="one")["task"])
        self.assertRaises(ValueError,o.send,"create",title="nested",phase=True,parent=stage)
        child=agent.send("create",title="work",parent=stage,executors=["editor"])["task"]
        next_stage=o.send("create",title="next",phase=True)["task"]
        tasks=o.read()["tasks"]
        self.assertNotIn("code",tasks[old])
        self.assertEqual([tasks[x]["code"] for x in (stage,child,next_stage)],["P00","P00-T1","P01"])
        self.assertEqual(tasks[child]["reviewer"],"owner")
        ep=o.send("claim",stage)["epoch"]
        self.assertRaises(ValueError,o.send,"submit",stage,epoch=ep,body="too early")
        a=agent.send("claim",child)
        f=agent.send("submit",child,epoch=a["epoch"],body="child")["frozen"]
        for action in ("review","accept"):
            o.send(action,child,frozen=f,reason="checked")
        o.send("submit",stage,epoch=ep,body="ready")
        self.assertRaises(ValueError,agent.send,"create",parent=stage,title="late")
        self.assertEqual(Board(self.db.home).snapshot("p")["tasks"][child]["code"],"P00-T1")

    def test_tags_cannot_change_signed_content(self):
        agent=self.issue(self.enroll())
        library=dict(name="资料",topics=["A","B","A"],reason="整理",revision=0)
        result=agent.send("configure_library",request_id="library",**library)
        self.assertEqual(result,agent.send("configure_library",request_id="library",**library))
        self.assertEqual(self.owner.read()["library"]["topics"],["A","B"])
        self.assertRaises(ValueError,agent.send,"configure_library",**library)
        t=agent.send("create",title="entry")["task"]
        o=self.owner
        o.send("claim",t)
        f=o.send("submit",t,epoch=1,body="original")["frozen"]
        for action in ("review","accept"):
            o.send(action,t,frozen=f,reason="checked")
        d=dict(id=1,tags=["部署","release"],revision=0,reason="检索")
        agent.send("index_memory",t,**d)
        self.assertRaises(ValueError,agent.send,"index_memory",t,**d)
        self.assertRaises(ValueError,agent.send,"withdraw",t,id=1,reason="x")
        self.assertRaises(ValueError,agent.send,"correct",t,id=1,body="o",reason="x")
        row,=agent.request("knowledge?task="+t+"&q=RELEASE")
        self.assertEqual((row["body"],row["source"],row["signer"]),("original",f,"owner"))
        self.enroll(epoch=2,rights=["create"])
        self.assertRaises(ValueError,agent.request,"knowledge")
        agent=self.issue(3)
        self.assertRaises(ValueError,agent.send,"configure_library",**dict(library,revision=1))
        self.assertRaises(ValueError,agent.send,"index_memory",t,**dict(d,revision=1))

    def test_folder_only_uses_bound_root(self):
        with patch("os.startfile",create=True) as open_dir:
            for data in ({"project":"else"},{"path":str(self.base)}):
                self.assertRaises(ValueError,self.owner.request,"folder",data)
            open_dir.assert_not_called()
            self.owner.request("folder",dict(project="p"))
            open_dir.assert_called_once_with(str(self.root.resolve()),"explore")
            self.root.rmdir()
            self.assertRaises(ValueError,self.owner.request,"folder",dict(project="p"))
            self.assertEqual(open_dir.call_count,1)
