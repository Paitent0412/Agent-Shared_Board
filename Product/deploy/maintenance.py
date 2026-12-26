"""离线安装和恢复。只向新目录写入版本和备份，原库与受管目录不覆盖。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

PRODUCT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PRODUCT/"src"))
from board import Board, Operation, Refused, packed, require
import dispatch
import playback
from nodes import safe_path

VERSION="0.2-dev2"
MODES=("personal","lan")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def files(root):
    require(root.is_dir() and not root.is_symlink() and not root.is_junction(),"目录缺失或链接")
    for item in sorted(root.iterdir()):
        require(not item.is_symlink() and not item.is_junction(),"禁止链接或目录联接")
        if item.is_dir():
            yield from files(item)
        else:
            require(item.is_file() and item.stat().st_nlink==1,"仅接受独立普通文件")
            yield item


def inventory(root):
    return {p.relative_to(root).as_posix():sha(p) for p in files(root) if p!=root/"manifest.json"}


def seal(root, **info):
    manifest=root/"manifest.json"
    info["files"]=inventory(root)
    manifest.write_text(packed(info),"utf8")
    return sha(manifest)


def verify(root,mode,kind,expected):
    path=safe_path(root,"manifest.json")
    require(sha(path)==expected,"清单摘要不符")
    info=json.loads(path.read_bytes())
    require(info["mode"]==mode and info["kind"]==kind and info["files"]==inventory(root),
            "形态不符或文件缺失、增加、损坏")
    if kind=="backup":
        require((root/"db/board.sqlite3").is_file() and (root/"config").is_dir() and
                (root/"projects").is_dir() and all((root/"projects"/str(i)/"Workflow").is_dir()
                 for i in range(len(info["projects"]))),"备份目录不完整")
    return info


def activate(install,mode,version,expected):
    require(re.fullmatch("[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}",version),"版本名无效")
    folder=safe_path(install,"versions/"+version)
    meta=verify(folder,mode,"program",expected)
    require(meta["version"]==version,"版本不符")
    current=install/"current.json"
    if current.exists():
        require(json.loads(current.read_bytes())["mode"]==mode,"安装形态不符")
    with tempfile.NamedTemporaryFile(dir=install,delete=False) as f:
        f.write(packed(dict(version=version,mode=mode,sha256=expected)).encode())
    os.replace(f.name,current)
    return dict(mode=mode,version=version,sha256=expected)


def install_version(install,mode,source=PRODUCT,version=VERSION):
    require(mode in MODES and re.fullmatch("[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}",version),"版本参数无效")
    install.mkdir(exist_ok=True,parents=True)
    folder=safe_path(install,"versions/"+version)
    require(not folder.exists() and not folder.is_relative_to(source.resolve()),"版本已安装或目录重叠")
    require((source/"src/server.py").is_file(),"程序源缺失")
    if mode=="lan":
        require((source/"src/lan.py").is_file(),"该版本不支持节点")
    folder.mkdir(parents=True)
    for part,exts in (("src",{".py",".css",".js",".html"}),("deploy",{".cmd",".ps1",".py"})):
        for path in files(source/part):
            if path.suffix not in exts or "测试" in path.name:
                continue
            if mode=="personal" and path.name=="lan.py":
                continue
            target=folder/path.relative_to(source)
            target.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(path,target)
    expected=seal(folder,mode=mode,kind="program",version=version)
    return activate(install,mode,version,expected)


def program(install,mode,entry):
    active=json.loads((install/"current.json").read_bytes())
    require(active["mode"]==mode and (entry=="server" or mode=="lan"),"交付形态不符")
    folder=safe_path(install,"versions/"+active["version"])
    verify(folder,mode,"program",active["sha256"])
    return folder/"src"/(entry+".py")


def sources(data,projects):
    result={}
    for path in files(data/"config"):
        require(path.suffix.lower() not in (".key",".pfx",".pem",".p12",".env"),"密钥须独立托管")
        result[path]="config/"+path.relative_to(data/"config").as_posix()
    for i,row in enumerate(projects):
        root=Path(row["root"])
        require(root.is_dir() and root.resolve()==root,"受管项目缺失或位置已变化")
        prefix=f"projects/{i}/"
        state=json.loads(row["state"])
        wf=root/"Workflow"
        if wf.exists():
            for path in files(wf):
                result[path]=prefix+path.relative_to(root).as_posix()
        for ref in state["files"]:
            if ref.get("obsolete"):
                continue
            path=safe_path(root,ref["path"])
            require(path.is_file() and path.stat().st_nlink==1 and sha(path)==ref["sha256"],
                    "登记的成果缺失或已变更")
            result[path]=prefix+ref["path"]
    return result


def backup(data,target,mode):
    require(not target.exists() and not target.resolve().is_relative_to(data.resolve()),"备份位置无效")
    require((data/"db/board.sqlite3").is_file() and (data/"config").is_dir(),"产品库或配置目录缺失")
    board=Board(data)
    with board.tx(True) as writer:
        projects=list(writer.execute("SELECT * FROM projects ORDER BY pid"))
        for row in projects:
            require(not target.resolve().is_relative_to(Path(row["root"]).resolve()),"备份必须在受管根外")
            if mode=="personal":
                require(not json.loads(row["state"]).get("network",{}).get("nodes"),"个人版不得混入节点库")
        paths=sources(data,projects)
        initial={dest:sha(src) for src,dest in paths.items()}
        target.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            folder=Path(tmp)/"bundle"
            for sub in ("db","config","projects"):
                (folder/sub).mkdir(parents=True)
            for i in range(len(projects)):
                (folder/"projects"/str(i)/"Workflow").mkdir(parents=True)
            dest=sqlite3.connect(folder/"db/board.sqlite3")
            try:
                with board.tx() as reader:
                    reader.backup(dest)
            finally:
                dest.close()
            for src,name in paths.items():
                path=safe_path(folder,name)
                path.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(src,path)
                require(sha(path)==initial[name],"复制期间文件变化")
            require(initial=={name:sha(src) for src,name in sources(data,projects).items()},"备份期间材料变化")
            stamp=seal(folder,kind="backup",mode=mode,version=VERSION,
                       projects=[r["pid"] for r in projects],at=time.time())
            verify(folder,mode,"backup",stamp)
            folder.rename(target)
    return dict(sha256=stamp,projects=len(projects),materials=len(paths),mode=mode)


def quarantine(cmd):
    """不复活旧节点和旧写权，外部已发动作须按原证据核账。"""
    state=cmd.s
    state["paused"]=True
    state["generation"]=state.get("generation",0)+1
    state["heartbeats"]={}
    for actor,host in state.get("hosts",{}).items():
        state["members"][actor]["authorized"]=False
        host["epoch"]+=1
        host.pop("issued",None)
        host.pop("session",None)
        host.pop("generation",None)
    net=state.get("network",{})
    for node in net.get("nodes",{}).values():
        node.update(enabled=False,seen=0)
    net.get("jobs",{}).clear()
    for t in state["tasks"].values():
        dispatch.revoke(state,t)
        t.pop("remote",None)
        if t["state"]=="执行中":
            cmd.release_workspace(t)
            t.update(epoch=t["epoch"]+1,holder=None,lease=0,state="等待处理",reason="恢复后重新核对")
    for row in state["calls"]:
        if row["status"]=="已发送":
            row.update(status="待核账",reason="还原后需核实原外部结果")
        elif row["status"]=="在途":
            row.update(status="已核销",actual=0,reason="还原后未发预留已释放")
        if row.get("delivery") in {"pending","delivering"}:
            row["delivery"]="closed"


def restore(bundle,target,mode,expected):
    require(not target.exists() and not target.resolve().is_relative_to(bundle.resolve()),"仅可还原至独立新目录")
    info=verify(bundle,mode,"backup",expected)
    require(info["version"]==VERSION,"须使用生成备份的维护版本还原")
    target=target.resolve()
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage=Path(tmp)/"restore"
        shutil.copytree(bundle,stage)
        verify(stage,mode,"backup",expected)
        data=stage/"data"
        data.mkdir()
        for part in ("db","config"):
            (stage/part).rename(data/part)
        board=Board(data)
        with board.tx(True) as c:
            require(c.execute("PRAGMA integrity_check").fetchone()[0]=="ok","数据库完整性异常")
            rows=list(c.execute("SELECT * FROM projects ORDER BY pid"))
            require(info["projects"]==[row["pid"] for row in rows],"项目映射不符")
            for i,row in enumerate(rows):
                pid=row["pid"]
                s=json.loads(row["state"])
                root=stage/"projects"/str(i)
                require((root/"Workflow").is_dir(),"项目资料缺失")
                cmd=Operation(s,root,"owner","restore",True)
                before=playback.frames(cmd)
                quarantine(cmd)
                for ref in s["files"]:
                    if not ref.get("obsolete"):
                        require(sha(safe_path(root,ref["path"]))==ref["sha256"],"成果引用失效")
                for task in s["tasks"].values():
                    if task["state"]=="已完成":
                        require(cmd.freeze(task)==task["frozen"],"验收摘要失效")
                detail=dict(playback=playback.record(cmd,before,"restore",{},{}),result={"paused":True})
                c.execute("INSERT INTO events(pid,actor,at,action,detail) VALUES(?,?,?,?,?)",
                          (pid,"owner",time.time(),"restore",packed(detail)))
                c.execute("UPDATE projects SET root=?,state=? WHERE pid=?",
                          (str(target/"projects"/str(i)),packed(s),pid))
        (stage/"manifest.json").rename(stage/"backup-manifest.json")
        stage.rename(target)
    return dict(mode=mode,paused=True,projects={pid:f"projects/{i}" for i,pid in enumerate(info["projects"])})


def main():
    require(sys.version_info[:3]==(3,14,6),"请使用 Python 3.14.6")
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("op",choices=["install","activate","backup","restore","verify","server","lan"])
    p.add_argument("mode",choices=MODES)
    p.add_argument("path",type=Path)
    p.add_argument("--target",type=Path)
    p.add_argument("--version",default=VERSION)
    p.add_argument("--sha256")
    a,rest=p.parse_known_args()
    if a.op in ("server","lan"):
        script=program(a.path,a.mode,a.op)
        args=rest[1:] if rest[:1]==["--"] else rest
        sys.exit(subprocess.call([sys.executable,"-B","-X","utf8",str(script),*args]))
    require(not rest,"未知参数")
    if a.op=="install":
        require(a.version==VERSION,"安装包版本不符")
        result=install_version(a.path,a.mode)
    elif a.op=="activate":
        result=activate(a.path,a.mode,a.version,a.sha256)
    elif a.op=="verify":
        info=verify(a.path,a.mode,"backup",a.sha256)
        result=dict(projects=len(info["projects"]),files=len(info["files"]))
    else:
        require(a.target,"请指定新目标目录")
        result=backup(a.path,a.target,a.mode) if a.op=="backup" else restore(a.path,a.target,a.mode,a.sha256)
    print(packed(result))


if __name__=="__main__":
    try:
        main()
    except (Refused,OSError,ValueError,sqlite3.Error,KeyError) as exc:
        sys.exit(str(exc) if isinstance(exc,Refused) else "目录、清单或数据库异常，停止操作")
