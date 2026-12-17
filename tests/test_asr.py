"""Integration test using synthesized Mandarin. No microphone or network."""
from array import array
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mac.asr import Recognizer


class ASRTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recognizer = Recognizer()

    def test_streaming_and_isolation(self):
        folder = Path(__file__).resolve().parents[1] / "build" / "asr"
        folder.mkdir(parents=True, exist_ok=True)
        aiff = folder / "test.aiff"
        try:
            subprocess.run(["say", "-v", "Tingting", "-o", aiff,
                            "你好，请帮我检查一下今天的工作计划。"], check=True)
            pcm = subprocess.check_output([
                "ffmpeg", "-loglevel", "error", "-i", aiff,
                "-ar", "16000", "-ac", "1", "-f", "s16le", "-",
            ])
        except (OSError, subprocess.SubprocessError) as err:
            self.skipTest(f"当前环境无法调用语音合成：{err}")
        samples = array("h")
        samples.frombytes(pcm[:len(pcm) - (len(pcm) % 2)])
        if sys.byteorder != "little":
            samples.byteswap()
        if len(samples) < 1600 or max((abs(x) for x in samples), default=0) < 200:
            self.skipTest("当前受限环境无法合成有效语音样本")
        speech, silence = self.recognizer.stream(), self.recognizer.stream()
        partials = []
        for offset in range(0, len(pcm), 640):
            chunk = pcm[offset:offset + 640]
            partials.append(speech.feed(chunk))
            self.assertEqual(silence.feed(bytes(len(chunk))), "")
        final = speech.finish()
        self.assertGreater(len(set(partials) - {""}), 1)
        self.assertIn("你好", final)
        self.assertIn("工作计划", final)
        self.assertEqual(speech.finish(), final)
        self.assertEqual(silence.finish(), "")
        with self.assertRaises(ValueError):
            speech.feed(pcm)

    def test_empty(self):
        self.assertEqual(self.recognizer.stream().finish(), "")


if __name__ == "__main__":
    unittest.main()
