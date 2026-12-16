import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from progress import parse_followup, parse_progress


class ProgressTest(unittest.TestCase):
    def test_all(self):
        for text in ("查进度", "差劲度", "看看任务进度", "正在执行哪些任务", "小柒助手，请查一下所有任务的进度。",
                     "小七助手，当前有哪些任务正在执行？", "现在有哪些任务", "现在正在运行的任务", "帮我看看任务列表"):
            self.assertEqual(parse_progress(text), "all", text)

    def test_latest(self):
        for text in ("上一个任务怎么样", "刚才那个任务怎么样了", "查看最新任务结果",
                     "小七，上一 个任务完成了吗？", "查一下刚才的任务进度"):
            self.assertEqual(parse_progress(text), "latest", text)

    def test_number(self):
        for text, number in (("任务1的结果", 1), ("三号任务进度", 3), ("第一项任务完成了吗", 1),
                             ("小七，帮我看一下第十个任务的状态。", 10), ("任务十一的进展", 11),
                             ("二十号任务的结果", 20), ("任务九十九怎么样了", 99), ("任务 105 的回复", 105)):
            self.assertEqual(parse_progress(text), number, text)

    def test_not_a_query(self):
        for text in ("", "任务", "帮我写一份任务进度报告", "给项目增加进度查询",
                     "在 Obsidian 查看最新任务结果", "任务1的结果发给小张", "任务0结果", "任务一百结果",
                     "任务1、2的结果", "查进度然后关闭任务", "取消上一个任务", "继续刚才那个任务"):
            self.assertIsNone(parse_progress(text), text)


class FollowupTest(unittest.TestCase):
    def test_followup_number_and_latest(self):
        for text, number in (("继续一号任务", 1), ("继续任务一", 1), ("继续第一个任务。", 1),
                             ("接着做第二项任务", 2), ("接着坐第二项任务", 2),
                             ("小七助手，帮我继续十二号任务", 12), ("继续任务编号 105", 105),
                             ("继续上一个任务", "latest"), ("继续刚才那个任务", "latest")):
            self.assertEqual(parse_followup(text), (number, ""), text)
            self.assertIsNone(parse_progress(text))

    def test_original_instruction_survives(self):
        for text, expected in (("继续任务1，帮我改下 README.md，保留 Foo Bar！", "帮我改下 README.md，保留 Foo Bar！"),
                               ("继续一号任务帮我总结一下", "帮我总结一下"),
                               ("小柒助手，请继续 第 一 个 任务：报出 1.2 版本", "报出 1.2 版本"),
                               ("继续一号任务，2026年有几天", "2026年有几天"),
                               ("继续一号任务，./test 有什么用", "./test 有什么用"),
                               ("继续一号任务，把费用改成 1，200 元", "把费用改成 1，200 元")):
            self.assertEqual(parse_followup(text), (1, expected), text)

    def test_invalid_or_multiple_targets(self):
        for text in ("继续任务", "继续", "继续第几个任务", "继续零号任务", "继续任务0",
                     "继续任务1.2", "继续任务1、2", "继续任务一点五", "继续任务一百",
                     "继续1.5号任务", "继续任务1 2", "继续1、2任务", "继续任务一和二", "继续一号任务和二号任务",
                     "继续任务二，继续第三项任务", "继续一号任务，或上一个任务"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_followup(text)

    def test_only_followup_requests(self):
        for text in ("", "继续写小说", "接着讲下一章", "帮我开发继续一号任务的功能",
                     "查进度", "一号任务结果", "怎么继续一号任务", "上一个任务怎么样了",
                     "继续优化任务调度", "继续第一章", "继续整理收集箱"):
            self.assertIsNone(parse_followup(text), text)


if __name__ == "__main__":
    unittest.main()
