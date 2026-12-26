"""在独立目录测试程序、产品数据、项目映射与恢复。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

PRODUCT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(PRODUCT/"src"),str(PRODUCT/"deploy")]
from board import Board, Refused, member
from server import check_local_data, open_project
from nodes import Hub, checksum
from maintenance import activate, backup, install_version, program, restore, verify, VERSION


class Deployment(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.data=self.root/"data"
        self.db=Board(self.data)
        self.bundle=self.root/"bundle"
        self.dest=self.root/"restored"
        (self.data/"config/settings.json").write_text('{"test":true}')
        for p in ("a","b"):
            root=self.root/p
            (root/"Workflow").mkdir(parents=True)
            (root/"Workflow/result.txt").write_text(p)
            self.db.register(p,root,{"user":member(grant="fixture")},cap=100)
            t=self.db.apply(p,"owner","create",dict(title=p,executors=["user"]))["task"]
            self.db.apply(p,"user","claim",dict(task=t))
            self.db.apply(p,"user","file",dict(task=t,epoch=1,path="Workflow/result.txt"))
        self.t=t

    def test_program_switch_and_manifest(self):
        for mode in ("personal","lan"):
            install=self.root/mode
            first=install_version(install,mode,version="fixture")
            next_release=install_version(install,mode)
            self.assertIn(VERSION,program(install,mode,"server").parts)
            if mode=="personal":
                self.assertFalse((program(install,mode,"server").parent/"lan.py").exists())
                self.assertRaises(Refused,program,install,mode,"lan")
            else:
                self.assertTrue(program(install,mode,"lan").exists())
            activate(install,mode,"fixture",first["sha256"])
            self.assertIn("fixture",program(install,mode,"server").parts)
            (install/"versions"/VERSION/"src/board.py").write_text("changed")
            self.assertRaises(Refused,activate,install,mode,VERSION,next_release["sha256"])
            self.assertIn("fixture",program(install,mode,"server").parts)

    def test_restore_pauses_calls_and_preserves_mapping(self):
        self.db.apply("a","owner","host_save",dict(actor="assistant",model="m",adapter="local",
                                              grant="fixture",seconds=3600))
        self.db.apply("a","user","reserve",dict(id="x",task=self.t,bound=1),internal=True)
        self.db.apply("a","user","start",dict(id="x",task=self.t),internal=True)
        stamp=backup(self.data,self.bundle,"personal")["sha256"]
        self.assertRaises(Refused,restore,self.bundle,self.dest,"lan",stamp)
        restore(self.bundle,self.dest,"personal",stamp)
        db=Board(self.dest/"data")
        for i,p in enumerate(("a","b")):
            root=self.dest/"projects"/str(i)
            self.assertEqual(open_project(db,root),p)
            self.assertEqual((root/"Workflow/result.txt").read_text(),p)
            snap=db.snapshot(p)
            self.assertTrue(snap["paused"])
            self.assertEqual(snap["files"][0]["integrity"],"一致")
            self.assertIsNone(snap["tasks"][self.t]["holder"])
            self.assertRaises(Refused,db.apply,p,"user","submit",dict(task=self.t,epoch=1,body="late"))
        self.assertEqual(db.snapshot("a")["calls"][0]["status"],"待核账")
        self.assertFalse(db.snapshot("a")["members"]["assistant"]["authorized"])
        self.assertTrue(self.db.snapshot("a")["members"]["assistant"]["authorized"])
        self.assertEqual(self.db.snapshot("a")["calls"][0]["status"],"已发送")
        self.assertRaises(Refused,restore,self.bundle,self.dest,"personal",stamp)

    def test_missing_extra_tampered_and_config(self):
        stamp=backup(self.data,self.bundle,"lan")["sha256"]
        path=self.bundle/"projects/0/Workflow/result.txt"
        path.write_text("corrupt")
        self.assertRaises(Refused,restore,self.bundle,self.dest,"lan",stamp)
        path.write_text("a")
        (self.bundle/"extra").write_text("x")
        self.assertRaises(Refused,verify,self.bundle,"lan","backup",stamp)
        (self.bundle/"extra").unlink()
        path.unlink()
        self.assertRaises(Refused,restore,self.bundle,self.dest,"lan",stamp)
        self.assertFalse(self.dest.exists())
        (self.data/"config/key.pem").write_text("fixture")
        self.assertRaises(Refused,backup,self.data,self.root/"bad","lan")

    def test_changed_source_and_nested_target(self):
        self.assertRaises(Refused,backup,self.data,self.root/"a/backup","personal")
        (self.root/"a/Workflow/result.txt").write_text("changed")
        self.assertRaises(Refused,backup,self.data,self.bundle,"personal")
        self.assertFalse(self.bundle.exists())

    def test_active_and_revoked_nodes_stay_disabled(self):
        check_local_data(self.data)
        for p in ("a","b"):
            hub=Hub(self.db,p)
            pin=checksum(p.encode())
            rule=dict(task=self.t,input="Workflow/result.txt",sha256=pin,output="out",
                      software=["math"],compute=1,data="test",tools=[])
            hub.admin("grant",node="user",actor="user",fingerprint=pin,software=["math"],
                      compute=1,tools=[],data=["test"],files=[rule],seconds=600,timeout=10)
            if p=="a":
                hub.admin("revoke",node="user")
        self.assertRaises(Refused,backup,self.data,self.bundle,"personal")
        self.assertRaises(Refused,check_local_data,self.data)
        stamp=backup(self.data,self.bundle,"lan")["sha256"]
        restore(self.bundle,self.dest,"lan",stamp)
        db=Board(self.dest/"data")
        for p in ("a","b"):
            self.assertRaises(Refused,Hub(db,p).remote,checksum(p.encode()),"sync",
                              dict(project=p,session="s",software=["math"],compute=1))
            self.assertFalse(Hub(db,p).admin("status")["nodes"]["user"]["enabled"])
            self.assertRaises(Refused,Hub(db,p).admin,"grant",node="new",actor="user",
                              fingerprint=checksum(p.encode()),files=[])

    def test_missing_configuration_and_empty_project_materials(self):
        (self.data/"config").rename(self.data/"offline")
        self.assertRaises(Refused,backup,self.data,self.bundle,"personal")
        (self.data/"offline").rename(self.data/"config")
        (self.root/"empty").mkdir()
        self.db.register("empty",self.root/"empty")
        stamp=backup(self.data,self.bundle,"personal")["sha256"]
        (self.bundle/"projects/2/Workflow").rmdir()
        self.assertRaises(Refused,verify,self.bundle,"personal","backup",stamp)
