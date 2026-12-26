"""两个离线回归入口须接受同一阶段的运行目录。"""
import json
from pathlib import Path
import shutil
import subprocess
import unittest


class RunDirectories(unittest.TestCase):
    def test_legacy_new_and_invalid(self):
        cases = {"P01/P01-T1": True, "P06/P06-T10": True, "P07/P08-T1": False,
                 "P07/P07-T0": False, "P16/P16-T1": False, "../P07/P07-T1": False,
                 "P07/../P07/P07-T1": False, "P07/P07-T2/sub": False}
        cases.update({f"P{i:02}/P{i:02}-T{j}": True for i in range(7, 16)
                      for j in (1, 10, 11, 12, 13)})
        paths = [f"Workflow/工作记录/{part}/20261225-120000-Local-01" for part in cases]
        scripts = [
            [shutil.which("pwsh") or "powershell", "-NoProfile", "-Command",
             "$paths=ConvertFrom-Json '" + json.dumps(paths, ensure_ascii=False) + "';"
             "foreach($p in $paths){try{& ./Product/deploy/运行测试.ps1 -RunDirectory $p -CheckOnly;"
             "Write-Output 1}catch{Write-Output 0}}"]]
        if shutil.which("node"):
            scripts.append(["node", "-e", "const run=require('./Product/tests/run_directory.cjs');"
                            "for(const p of " + json.dumps(paths) + "){process.argv[2]=p;"
                            "try{run(['P01-T1']); console.log(1)}catch{console.log(0)}}"])
        for args in scripts:
            with self.subTest(entry=args[0]):
                result = subprocess.check_output(args, cwd=Path(__file__).resolve().parents[2], timeout=45)
                self.assertEqual(list(map(int, result.split())), list(cases.values()))
