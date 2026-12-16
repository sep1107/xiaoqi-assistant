"""USB setup: the command sent via adb contains a one-use challenge only."""
import argparse
import base64
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess as sp

from network import Remote, route

PRIVATE = Path.home() / "Library/Application Support/S1Voice"
PKG = "io.github.sep1107.s1voice"
PORT = 28761


def hosts():
    yield "127.0.0.1"
    for interface in ("en0", "en1"):
        value = sp.run(["/usr/sbin/ipconfig", "getifaddr", interface], capture_output=True, text=True).stdout.strip()
        if value and route(value) == 'local':
            yield value


def pair(remote=False):
    os.umask(0o077)
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    key, cert, token = PRIVATE / "server.key", PRIVATE / "server.pem", PRIVATE / "device.token"
    if not cert.exists():
        sp.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
                "-keyout", key, "-out", cert, "-days", "730", "-subj", "/CN=S1Voice"], check=True, stderr=sp.DEVNULL)
    if not token.exists():
        token.write_text(secrets.token_hex(32))
    data = {"hosts": list(dict.fromkeys(hosts())), "token": token.read_text().strip(),
            "cert": base64.b64encode(ssl.PEM_cert_to_DER_cert(cert.read_text())).decode()}
    adb = ["adb", "-d"]
    if sp.check_output(adb + ["shell", "getprop", "ro.product.model"], text=True).strip() != "S1 AI Recorder":
        raise SystemExit("请只接入要配对的 S1")
    policy = PRIVATE / "remote.json"
    binding = None
    if remote or policy.exists():
        binding = Remote.from_usb(adb)
        if not remote and Remote.active(policy) != binding:
            raise SystemExit("远程设备身份已变化。请先核实设备，再用 --remote 重新授权。")
        data["remote"] = binding.mac
    sp.run(adb + ["shell", "am", "force-stop", PKG], check=True)
    reverse = sp.check_output(adb + ["reverse", "--list"], text=True).splitlines()
    if not any(line.split()[-2:] == ["tcp:28761", "tcp:28761"] for line in reverse):
        sp.run(adb + ["reverse", "--no-rebind", "tcp:28761", "tcp:28761"], check=True)
    with socket.create_server(("127.0.0.1", 0)) as local:
        local.settimeout(12)
        sp.run(adb + ["reverse", "--no-rebind", "tcp:28762", "tcp:%d" % local.getsockname()[1]], check=True)
        try:
            nonce = secrets.token_hex(24)
            proc = sp.Popen(adb + ["shell", "am", "broadcast", "-f", "0x20", "-n", PKG + "/.PairReceiver",
                                   "--es", "nonce", nonce], stdout=sp.DEVNULL)
            with local.accept()[0] as s:
                s.settimeout(5)
                rd = s.makefile("rb")
                if not secrets.compare_digest(rd.readline(80).strip(), nonce.encode()):
                    raise SystemExit("配对校验失败")
                s.sendall(json.dumps(data).encode() + b"\n")
                if rd.readline(20) != b"paired\n":
                    raise SystemExit("设备未确认保存")
            proc.wait(timeout=5)
        finally:
            sp.run(adb + ["reverse", "--remove", "tcp:28762"], check=True)
    if binding:
        binding.save(policy)
    sp.run(adb + ["shell", "am", "start", "-W", "-n", PKG + "/.MainActivity"], check=True)
    print("S1 已配对，已绑定远程设备。" if binding else "S1 已配对，已写入 USB 和局域网地址。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--remote", action="store_true", help="用当前 USB 连接的 S1 绑定远程访问")
    pair(parser.parse_args().remote)
