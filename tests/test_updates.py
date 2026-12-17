"""Simulated release checks. No external API or local account is used."""
import base64
import hashlib
from io import BytesIO
import json
from pathlib import Path
import queue
import sys
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from updates import Updates, _fetch, _LATEST, _MAX, _release, _ReleaseRedirect


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.events = queue.Queue()
        self.updates = Updates(lambda *args, **fields: self.events.put((*args, fields)))
        self.addCleanup(self.updates.close)
        self.apk = b"abc" * 10000
        self.url = "https://github.com/sep1107/xiaoqi-assistant/releases/download/v0.7.0/S1Voice.apk"
        self.digest = hashlib.sha256(self.apk).hexdigest()
        self.asset = dict(name="S1Voice.apk", browser_download_url=self.url, state="uploaded",
                          size=len(self.apk), digest="sha256:" + self.digest)
        self.release = dict(draft=False, prerelease=False, tag_name="v0.7.0", assets=[self.asset])
        self.fetch = self.enterContext(patch("updates._fetch"))
        self.fetch.return_value = json.dumps(self.release).encode()

    def event(self, expected, ident):
        kind, key, text, fields = self.events.get(timeout=2)
        self.assertEqual((kind, key), (expected, ident))
        return text, fields

    def check(self):
        self.updates.request("update_check", "one")
        text, fields = self.event("update_info", "one")
        self.assertEqual(text, "")
        self.assertEqual(fields, dict(version="0.7.0", size=len(self.apk), sha256=self.digest))
        self.assertEqual(self.fetch.call_args.args[0], _LATEST)

    def test_exact_release_and_ordered_chunks(self):
        self.check()
        self.fetch.return_value = self.apk
        self.updates.request("update_download", "two")
        chunks = [base64.b64decode(self.event("update_chunk", "two")[0], validate=True)
                  for _ in range(3)]
        self.assertEqual([len(c) for c in chunks[:2]], [12288, 12288])
        self.assertEqual(b"".join(chunks), self.apk)
        self.event("update_done", "two")
        self.assertEqual(self.fetch.call_args.args[:2], (self.url, len(self.apk)))
        self.updates.request("update_download", "again")
        self.event("update_error", "again")
        self.assertEqual(self.fetch.call_count, 2)

    def test_reject_incomplete_or_untrusted_metadata(self):
        for change in (dict(prerelease=True), dict(draft=True), dict(tag_name="v1.1"),
                       dict(assets=[]), dict(assets=[self.asset, self.asset])):
            with self.assertRaises(ValueError):
                _release(json.dumps(self.release | change))
        for change in (dict(size=True), dict(size=0), dict(size=_MAX+1), dict(digest="sha256:ab"),
                       dict(state="open"), dict(browser_download_url=self.url + "?other=1")):
            with self.assertRaises(ValueError):
                _release(json.dumps(self.release | dict(assets=[self.asset | change])))

    def test_no_partial_chunk_on_mismatch(self):
        for bad in (self.apk[:-1], self.apk + b"!", self.apk[::-1]):
            self.fetch.return_value = json.dumps(self.release).encode()
            self.check()
            self.fetch.return_value = bad
            self.updates.request("update_download", "two")
            self.event("update_error", "two")

    def test_failed_check_forgets_previous_release_and_hides_error_context(self):
        self.check()
        self.fetch.side_effect = OSError("private")
        self.updates.request("update_check", "retry")
        self.assertNotIn("private", self.event("update_error", "retry")[0])
        self.updates.request("update_download", "two")
        self.event("update_error", "two")
        self.assertEqual(self.fetch.call_count, 4)

    def test_transient_errors_restart_from_zero_before_streaming(self):
        manifest = json.dumps(self.release).encode()
        self.fetch.side_effect = [OSError(), manifest[:-2], manifest, self.apk[:-1], self.apk]
        self.check()
        self.updates.request("update_download", "fresh")
        chunks = [base64.b64decode(self.event("update_chunk", "fresh")[0]) for _ in range(3)]
        self.event("update_done", "fresh")
        self.assertEqual(b"".join(chunks), self.apk)
        self.assertEqual(self.fetch.call_count, 5)

    def test_busy_and_disconnect(self):
        started, resume = threading.Event(), threading.Event()

        def slow(*args):
            started.set()
            resume.wait(2)
            return json.dumps(self.release)

        self.fetch.side_effect = slow
        self.updates.request("update_check", "one")
        try:
            self.assertTrue(started.wait(1))
            self.updates.request("update_check", "other")
            self.event("update_error", "other")
            self.updates.close()
        finally:
            resume.set()
        self.assertTrue(self.updates.pending.acquire(timeout=2))
        self.updates.pending.release()
        self.assertTrue(self.events.empty())

    def test_reject_foreign_and_non_https_redirects(self):
        handler = _ReleaseRedirect()
        for url in ("http://objects.githubusercontent.com/x", "https://example.com/x",
                    "https://release-assets.githubusercontent.com@example.com/x"):
            with self.assertRaises(ValueError):
                handler.redirect_request(Request(self.url), None, 302, "", {}, url)
        url = "https://release-assets.githubusercontent.com/github-production-release-asset/x"
        self.assertEqual(handler.redirect_request(Request(self.url), None, 302, "", {}, url).full_url, url)

    def test_enforce_actual_download_limit_without_content_length(self):
        with patch("updates.build_opener") as opener:
            source = BytesIO(b"12345")
            source.status, source.headers = 200, {}
            opener.return_value.open.return_value = source
            with self.assertRaises(ValueError):
                _fetch(self.url, 4, threading.Event())
            self.assertTrue(source.closed)

    def test_bridge_version_matches_readme_and_codex_client(self):
        from version import BRIDGE_VERSION
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"Mac 桥接 {BRIDGE_VERSION}", readme)
