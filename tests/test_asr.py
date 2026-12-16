"""Integration test using synthesized Mandarin. No microphone or network."""
import subprocess
import unittest
from pathlib import Path

from mac.asr import Recognizer


class ASRTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recognizer = Recognizer()

    def test_streaming_and_isolation(self):
        folder = Path(__file__).resolve().parents[1] / "build" / "asr"
        folder.mkdir(parents=True, exist_ok=True)
        aiff = folder / "test.aiff"
        subprocess.run(["say", "-v", "Tingting", "-o", aiff,
                        "你好，请帮我检查一下今天的工作计划。"], check=True)
        pcm = subprocess.check_output([
            "ffmpeg", "-loglevel", "error", "-i", aiff,
            "-ar", "16000", "-ac", "1", "-f", "s16le", "-",
        ])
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
