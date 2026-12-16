from pathlib import Path
import plistlib
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from install_autostart import install


class AutostartTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = base / "应用 Apps" / "小柒助手"
        self.root.mkdir(parents=True, mode=0o700)
        self.launcher = self.root / "启动小柒助手.command"
        self.launcher.write_text("exit 1\n")
        self.home = base / "测试 用户"
        self.agents = self.home / "Library" / "LaunchAgents"
        self.label = "io.github.sep1107.s1voice.bridge"
        self.target = self.agents / f"{self.label}.plist"

    def test_gui_config_and_repeat_install(self):
        self.assertEqual(install(self.root, self.home), self.target)
        info = self.target.stat()
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        config = plistlib.loads(self.target.read_bytes())
        self.assertEqual(config["Label"], self.label)
        self.assertEqual(config["ProgramArguments"], ["/bin/bash", str(self.launcher)])
        self.assertEqual(config["WorkingDirectory"], str(self.root))
        self.assertEqual(config["LimitLoadToSessionType"], "Aqua")
        self.assertTrue(config["RunAtLoad"])
        self.assertTrue(config["KeepAlive"])
        self.assertGreaterEqual(config["ThrottleInterval"], 10)
        self.assertEqual(config["Umask"], 0o077)
        self.assertEqual(config["StandardOutPath"], str(self.root / "build/bridge.log"))
        self.assertEqual(config["StandardErrorPath"], str(self.root / "build/bridge-errors.log"))
        self.assertEqual(install(self.root, self.home), self.target)
        self.assertEqual(self.target.stat().st_ino, info.st_ino)
        self.assertEqual(list(self.agents.iterdir()), [self.target])

    def test_existing_config_is_preserved(self):
        self.agents.mkdir(parents=True)
        self.target.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            install(self.root, self.home)
        self.assertEqual(self.target.read_bytes(), b"existing")

    def test_rejects_linked_target(self):
        self.agents.mkdir(parents=True)
        self.target.symlink_to(self.launcher)
        with self.assertRaises(PermissionError):
            install(self.root, self.home)
        self.assertTrue(self.target.is_symlink())

    def test_rejects_unsafe_directory(self):
        self.agents.mkdir(parents=True)
        self.agents.chmod(0o777)
        with self.assertRaises(PermissionError):
            install(self.root, self.home)
        self.assertFalse(self.target.exists())

    def test_missing_launcher(self):
        with self.assertRaises(FileNotFoundError):
            install(self.root.parent, self.home)
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
