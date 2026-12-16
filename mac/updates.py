"""Relay one checked, public GitHub release over a paired S1 connection."""
import base64
import hashlib
import json
import re
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request


_REPO = "sep1107/xiaoqi-assistant"
_LATEST = f"https://api.github.com/repos/{_REPO}/releases/latest"
_MAX = 8 * 1024 * 1024
_CHUNK = 12 * 1024
_SLOTS = threading.BoundedSemaphore(2)


class _ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc not in (
                "release-assets.githubusercontent.com", "objects.githubusercontent.com",
                "github-releases.githubusercontent.com"):
            raise ValueError("Unexpected release redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url, limit, closed):
    deadline = time.monotonic() + 20
    req = Request(url, headers={"User-Agent": "xiaoqi-assistant"})
    data = bytearray()
    with build_opener(_ReleaseRedirect()).open(req, timeout=10) as response:
        if response.status != 200 or int(response.headers.get("Content-Length", 0)) > limit:
            raise ValueError
        while not closed.is_set() and time.monotonic() < deadline:
            block = response.read1(min(65536, limit + 1 - len(data)))
            if not block:
                return data
            data.extend(block)
            if len(data) > limit:
                raise ValueError
    raise TimeoutError


def _verified(url, size, closed, digest=None):
    """Retry a fresh GET after a dropped or incomplete response. Never forward failed bytes."""
    for attempt in range(3):
        try:
            data = _fetch(url, size, closed)
            if digest is None:
                return _release(data)
            if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError
            return data
        except HTTPError as exc:
            if exc.code < 500 or attempt == 2:
                raise
        except (OSError, ValueError, KeyError, TypeError):
            if attempt == 2:
                raise
        if closed.wait(0.25 * (attempt + 1)):
            raise TimeoutError


def _release(data):
    release = json.loads(data)
    tag = release["tag_name"]
    if (release["draft"] is not False or release["prerelease"] is not False
            or not re.fullmatch(r"v(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", tag)):
        raise ValueError
    asset, = [a for a in release["assets"] if a["name"] == "S1Voice.apk"]
    size = asset["size"]
    url = f"https://github.com/{_REPO}/releases/download/{tag}/S1Voice.apk"
    if (asset["browser_download_url"] != url or asset["state"] != "uploaded"
            or type(size) is not int or not 0 < size <= _MAX
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", asset["digest"])):
        raise ValueError
    return url, dict(version=tag[1:], size=size, sha256=asset["digest"][7:])


class Updates:
    def __init__(self, emit):
        self.emit = emit
        self.closed = threading.Event()
        self.pending = threading.Lock()
        self.checked = None

    def close(self):
        self.closed.set()

    def request(self, kind, ident):
        if self.closed.is_set():
            return
        if not self.pending.acquire(blocking=False):
            self.emit("update_error", ident, "正在处理更新，请稍后再试。")
            return
        threading.Thread(target=self._serve, args=(kind, ident), daemon=True).start()

    def _serve(self, kind, ident):
        fields = {}
        reply, text = "update_error", "更新服务繁忙，请稍后重试。"
        slot = _SLOTS.acquire(blocking=False)
        try:
            checked, self.checked = self.checked, None
            if slot and kind == "update_check":
                self.checked = _verified(_LATEST, 512 * 1024, self.closed)
                fields = self.checked[1]
                reply, text = "update_info", ""
            elif slot and kind == "update_download" and checked:
                url, info = checked
                apk = _verified(url, info["size"], self.closed, info["sha256"])
                for pos in range(0, len(apk), _CHUNK):
                    chunk = base64.b64encode(apk[pos:pos + _CHUNK]).decode("ascii")
                    if self.closed.is_set() or self.emit("update_chunk", ident, chunk) is False:
                        return
                reply, text = "update_done", ""
            elif slot:
                text = "请先重新检查版本。"
        except HTTPError as exc:
            text = "暂时没有可用的正式版。" if exc.code == 404 else "GitHub 暂不可用，请稍后重试。"
        except (ValueError, KeyError, TypeError, RecursionError):
            text = "版本信息或安装包校验失败。"
        except Exception:
            text = "无法获取更新，请检查 Mac 网络后重试。"
        finally:
            if slot:
                _SLOTS.release()
            self.pending.release()
        if not self.closed.is_set():
            self.emit(reply, ident, text, **fields)
