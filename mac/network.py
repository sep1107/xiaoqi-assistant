"""Only an explicitly USB-paired Tailscale node can use the remote listener."""
from dataclasses import asdict, dataclass
import ipaddress
import json
import os
import re
import subprocess as sp
from tempfile import NamedTemporaryFile

TAILSCALE = "/opt/homebrew/bin/tailscale"
TAILNET = ipaddress.IPv4Network("100.64.0.0/10")
TAILNET6 = ipaddress.IPv6Network("fd7a:115c:a1e0::/48")
LAN = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def route(host):
    if host == "127.0.0.1":
        return "usb"
    ip = ipaddress.ip_address(host)
    if ip.version == 6:
        return "remote" if ip in TAILNET6 and not ip.scope_id else ""
    if ip in TAILNET:
        return "remote"
    if any(ip in net for net in LAN):
        return "local"
    return ""


def tailscale(*args):
    return json.loads(sp.check_output([TAILSCALE, *args], stderr=sp.DEVNULL, timeout=3))


def mac_addresses():
    state = tailscale("status", "--json", "--peers=false")
    if state["BackendState"] != "Running" or not state["Self"]["Online"]:
        raise ValueError("not connected")
    addresses = [ipaddress.ip_address(a) for a in state["TailscaleIPs"] if route(a) == "remote"]
    if not addresses:
        raise ValueError("no tunnel")
    return addresses


def node_id(ip):
    node = tailscale("whois", "--json", ip)["Node"]
    ident = node["StableID"]
    cidr = f"{ip}/{ipaddress.ip_address(ip).max_prefixlen}"
    if not isinstance(ident, str) or not ident or cidr not in node["Addresses"]:
        raise ValueError("unknown device")
    return ident


UNAVAILABLE = (OSError, sp.SubprocessError, KeyError, TypeError, ValueError)


@dataclass(frozen=True)
class Remote:
    mac: str
    device: str
    node: str

    @classmethod
    def from_usb(cls, adb):
        try:
            addresses = sp.check_output(adb + ["shell", "ip", "-o", "addr", "show"],
                                        text=True, timeout=5)
            matches = re.findall(r"^\d+:\s+tun\d+\s+inet6?\s+([0-9a-fA-F:.]+)/", addresses, re.M)
            devices = [ipaddress.ip_address(a) for a in matches if route(a) == "remote"]
            if not devices:
                raise ValueError("no tunnel")
            local = mac_addresses()
            # Prefer IPv6 to avoid conflicting carrier-grade NAT routes.
            for version in (6, 4):
                peers = [a for a in devices if a.version == version]
                hosts = [a for a in local if a.version == version]
                if peers and hosts:
                    device, = peers
                    mac, = hosts
                    if mac == device:
                        raise ValueError("same device")
                    return cls(str(mac), str(device), node_id(str(device)))
        except UNAVAILABLE:
            pass
        raise SystemExit("未能核实这台 S1。请在两端连接同一 Tailscale 网络后再配对，原配置未改。")

    def save(self, path):
        with NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
            json.dump(asdict(self), out)
        os.replace(out.name, path)

    @classmethod
    def active(cls, path):
        try:
            policy = cls(**json.loads(path.read_text()))
            if (route(policy.device) == "remote" and policy.device != policy.mac
                    and ipaddress.ip_address(policy.mac) in mac_addresses()
                    and ipaddress.ip_address(policy.mac).version == ipaddress.ip_address(policy.device).version):
                return policy
        except UNAVAILABLE:
            pass
        return None

    def accepts(self, ip):
        try:
            return ip == self.device and node_id(ip) == self.node
        except UNAVAILABLE:
            return False
