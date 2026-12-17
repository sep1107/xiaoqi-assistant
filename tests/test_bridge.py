from pathlib import Path
import base64
import sys
import unittest
from unittest.mock import Mock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from bridge import Bridge, Draft


class BindingTest(unittest.TestCase):
    def test_missing_binding_never_falls_back_to_writable_vault(self):
        with patch.object(Path, "read_text", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(RuntimeError, "置顶聊天绑定"):
                Bridge(Path.home() / "Documents/Obsidian")


class DraftTest(unittest.TestCase):
    def setUp(self):
        recognizer = Mock()
        self.audio = recognizer.stream.return_value
        self.audio.feed.return_value = "草稿"
        self.audio.finish.return_value = "最终文字"
        self.draft = Draft(recognizer)
        self.emit = Mock()
        self.ident = str(uuid.uuid4())
        self.accept("begin")
        self.accept("pcm", base64.b64encode(b"\x01\x00").decode())
        self.emit.assert_called_with("partial", self.ident, "草稿")

    def accept(self, kind, value=None):
        return self.draft.accept(kind, value or self.ident, self.emit)

    def test_exactly_once(self):
        self.assertIsNone(self.accept("send"))
        self.assertIsNone(self.accept("end"))
        self.emit.assert_called_with("final", self.ident, "最终文字")
        self.assertIsNone(self.accept("send", str(uuid.uuid4())))
        self.assertEqual(self.accept("send"), "最终文字")
        self.assertIsNone(self.accept("send"))

    def test_cancel_before_final(self):
        self.accept("cancel")
        self.accept("end")
        self.assertIsNone(self.accept("send"))
        self.audio.finish.assert_not_called()

    def test_cancel_after_final(self):
        self.accept("end")
        self.accept("cancel")
        self.assertIsNone(self.accept("send"))

    def test_empty(self):
        self.audio.finish.return_value = " "
        self.accept("end")
        self.assertIsNone(self.accept("send"))

    def test_wrong_order(self):
        self.accept("end")
        self.accept("begin", str(uuid.uuid4()))
        self.assertIsNone(self.accept("send"))

    def test_bad_pcm(self):
        with self.assertRaises(ValueError):
            self.accept("pcm", "YQ==")

    def test_edited_override_and_validation(self):
        self.assertIsNone(self.draft.accept("send", self.ident, self.emit, override="过早提交"))
        self.accept("end")
        self.assertIsNone(self.draft.accept("send", self.ident, self.emit, override="   "))
        self.emit.assert_called_with("error", self.ident, "文字不能为空，请补充内容或取消。")
        self.assertIsNone(self.draft.accept("send", self.ident, self.emit, override="字" * 2001))
        self.assertEqual(self.draft.accept("send", self.ident, self.emit, override="  反重力查看项目  "),
                         "反重力查看项目")
        self.assertIsNone(self.draft.accept("send", self.ident, self.emit, override="重复提交"))
