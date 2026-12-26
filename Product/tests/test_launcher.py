"""启动器使用隔离目录，仅执行启动前检查。"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


@unittest.skipUnless(os.name == "nt", "Windows 启动器")
class LauncherTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ["BOARD_TEST_TMP"])
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        (self.work / "项目 示例").mkdir()
        ps = shutil.which("pwsh") or shutil.which("powershell")
        self.assertIsNotNone(ps)
        self.entries = {
            "cmd": [str(DEPLOY / "启动工作台.cmd"), "--check", "--root"],
            "ps1": [ps, "-NoProfile", "-NonInteractive", "-File",
                    str(DEPLOY / "启动工作台.ps1"), "-Check", "-Root"],
        }

    def check(self, entry, *, runtime=None, project="项目 示例", error=None):
        env = dict(os.environ, LOCALAPPDATA=str(self.work / "local"))
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
        env.pop("AGENTBOARD_PYTHON", None)
        if runtime is not None:
            env["AGENTBOARD_PYTHON"] = str(runtime)
        proc = subprocess.run([*entry, project], cwd=self.work, env=env,
                              capture_output=True, timeout=20)
        output = (proc.stdout + proc.stderr).decode("utf8", errors="replace")
        if error:
            self.assertNotEqual(proc.returncode, 0, output)
            self.assertIn(error, output)
        else:
            self.assertEqual(proc.returncode, 0, output)
            self.assertIn("Python 3.14.6", output)
            self.assertIn("SQLite", output)
        self.assertNotIn("/#", output)
        self.assertFalse((self.work / "local/AgentBoard").exists())
        self.assertEqual(list((self.work / "项目 示例").iterdir()), [])

    def test_path_and_pin(self):
        for name, entry in self.entries.items():
            with self.subTest(name=name):
                self.check(entry)
                self.check(entry, runtime=sys.executable)

    def test_invalid_pin_never_falls_back(self):
        for name, entry in self.entries.items():
            with self.subTest(name=name):
                self.check(entry, runtime=self.work / "missing python.exe", error="AGENTBOARD_PYTHON")

    def test_missing_project_preserves_error(self):
        for name, entry in self.entries.items():
            with self.subTest(name=name):
                self.check(entry, runtime=sys.executable, project="missing", error="项目目录不存在")
        self.assertFalse((self.work / "missing").exists())
