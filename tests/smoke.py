"""Opt-in local TLS + ASR + real Codex check. Sends only whitelisted synthetic speech."""
from pathlib import Path
import base64
import json
import socket
import ssl
import subprocess
import sys
import threading
import uuid

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "mac"))
from bridge import Bridge, Server, Peer, PRIVATE

work = root / "build" / "codex-test"
work.mkdir(parents=True, exist_ok=True)
phrase = "请回复连接成功"
aiff = work / "smoke.aiff"
subprocess.run(["say", "-v", "Tingting", "-r", "165", "-o", aiff, phrase], check=True)
pcm = subprocess.check_output(["ffmpeg", "-loglevel", "error", "-i", aiff,
                               "-ar", "16000", "-ac", "1", "-f", "s16le", "-"])
app = Bridge(work)
context = ssl.create_default_context(cafile=str(PRIVATE / "server.pem"))
context.check_hostname = False
with Server(("127.0.0.1", 0), Peer) as srv:
    srv.app = app
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with context.wrap_socket(socket.create_connection(srv.server_address)) as peer:
            peer.settimeout(90)
            rd = peer.makefile("rb")
            def write(**data):
                peer.sendall(json.dumps(data).encode() + b"\n")

            def wait(kind):
                events = []
                while True:
                    event = json.loads(rd.readline())
                    events.append(event["type"])
                    if event["type"] == "error":
                        raise RuntimeError(event["text"])
                    if event["type"] == kind:
                        print(kind, "events", len(events))
                        return event["text"]

            write(token=app.token)
            assert wait("ready") == work.name
            ident = str(uuid.uuid4())
            write(type="begin", value=ident)
            for i in range(0, len(pcm), 2560):
                write(type="pcm", value=base64.b64encode(pcm[i:i+2560]).decode())
            write(type="end", value=ident)
            wait("partial")
            text = wait("final")
            print("synthetic:", text)
            assert text == phrase, "Unexpected ASR result; no prompt sent"
            write(type="send", value=ident)
            answer = wait("done")
            print("answer:", answer[:35])
            assert "连接成功" in answer
    finally:
        srv.shutdown()
        app.codex.close()
