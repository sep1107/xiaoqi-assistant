"""Synthetic device identities. No account, ADB, or live Tailscale required."""
import json
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mac"))
from bridge import Server, refresh
from network import Remote, mac_addresses, route
from tasks import Task, TaskBoard

MAC, S1, OTHER = "100.72.5.8", "100.89.0.4", "100.72.5.9"
WIFI = "192.168.3.8"
USB = "127.0.0.1"
POLICY = Remote(MAC, S1, "paired")
WHOIS = {"Node": {"StableID": "paired", "Addresses": [S1 + "/32"]}}
ONLINE = {"BackendState": "Running", "Self": {"Online": True}, "TailscaleIPs": [MAC, "fd00::1"]}


class RemoteTest(unittest.TestCase):
    def test_allowed_ranges(self):
        for addr in ("0.0.0.0", "127.0.0.2", "169.254.1.1", "8.8.8.8", "100.128.1.2", "172.32.0.1"):
            self.assertEqual(route(addr), "")
        self.assertEqual([route(addr) for addr in (USB, WIFI, MAC)], ["usb", "local", "remote"])

    @patch("network.sp.check_output")
    def test_usb_pair_only_with_known_tunnel(self, output):
        tunnel = "5: tun0    inet " + S1 + "/32 scope global tun0\n"
        lan = "4: wlan0    inet " + WIFI + "/24 scope global wlan0\n"
        output.side_effect = [lan + tunnel, json.dumps(ONLINE), json.dumps(WHOIS)]
        self.assertEqual(Remote.from_usb(["adb", "-d"]), POLICY)
        self.assertEqual(output.call_args.args[0][-3:], ["whois", "--json", S1])
        for bad in (lan, tunnel * 2, tunnel.replace("tun0", "wlan0"), tunnel.replace(S1, MAC)):
            output.side_effect = [bad, json.dumps(ONLINE)]
            with self.assertRaises(SystemExit):
                Remote.from_usb(["adb", "-d"])

    @patch("network.sp.check_output")
    def test_usb_prefers_verified_tailscale_ipv6(self, output):
        mac, dev = "fd7a:115c:a1e0::10", "fd7a:115c:a1e0::20"
        tunnel = f"5: tun0    inet {S1}/32 scope global\n5: tun0    inet6 {dev}/128 scope global\n"
        status = json.dumps(dict(ONLINE, TailscaleIPs=[MAC, mac]))
        whois = json.dumps({"Node": {"StableID": "paired", "Addresses": [S1 + "/32", dev + "/128"]}})
        output.side_effect = [tunnel, status, whois, whois, status]
        policy = Remote.from_usb(["adb", "-d"])
        self.assertEqual(policy, Remote(mac, dev, "paired"))
        self.assertTrue(policy.accepts(dev))
        self.assertFalse(policy.accepts(S1))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "policy"
            policy.save(path)
            self.assertEqual(Remote.active(path), policy)
        output.side_effect = [tunnel, status, json.dumps(WHOIS)]
        with self.assertRaises(SystemExit):
            Remote.from_usb(["adb", "-d"])
        output.side_effect = [tunnel, json.dumps(ONLINE), json.dumps(WHOIS)]
        self.assertEqual(Remote.from_usb(["adb", "-d"]), POLICY)

    def test_ipv6_scope_and_peer_identity(self):
        mac, dev = "fd7a:115c:a1e0::10", "fd7a:115c:a1e0::20"
        for addr in ("::1", "::", "::ffff:100.64.1.1", "2001:db8::1", "fd7a:115c:a1e1::1", dev + "%1"):
            self.assertEqual(route(addr), "")
        server = Mock(server_address=(mac, 28761, 0, 0), remote=Remote(mac, dev, "paired"))
        with patch("network.node_id", return_value="paired"):
            self.assertTrue(Server.verify_request(server, None, (dev, 12345, 0, 0)))
            self.assertFalse(Server.verify_request(server, None, (mac, 12345, 0, 0)))
        with patch("network.node_id", return_value="changed"):
            self.assertFalse(Server.verify_request(server, None, (dev, 12345, 0, 0)))

    @patch("network.tailscale")
    def test_down_or_wrong_network(self, ts):
        for bad in (dict(ONLINE, BackendState="Stopped"), dict(ONLINE, Self={"Online": False}),
                    dict(ONLINE, TailscaleIPs=[WIFI])):
            ts.return_value = bad
            with self.assertRaises(ValueError):
                mac_addresses()

    @patch("network.tailscale")
    def test_private_policy_and_fail_closed(self, ts):
        with tempfile.TemporaryDirectory() as home:
            path = Path(home) / "remote.json"
            self.assertIsNone(Remote.active(path))
            path.write_text("invalid")
            self.assertIsNone(Remote.active(path))
            ts.assert_not_called()
            POLICY.save(path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            ts.return_value = ONLINE
            self.assertEqual(Remote.active(path), POLICY)
            ts.return_value = dict(ONLINE, TailscaleIPs=[OTHER])
            self.assertIsNone(Remote.active(path))
            ts.side_effect = FileNotFoundError()
            self.assertIsNone(Remote.active(path))

    @patch("network.tailscale")
    def test_remote_requires_exact_ip_and_stable_id_before_tls(self, ts):
        server = Mock(server_address=(MAC, 28761), remote=POLICY)
        def allowed(ip):
            return Server.verify_request(server, None, (ip, 12345))
        self.assertFalse(allowed(OTHER))
        self.assertFalse(allowed(WIFI))
        ts.assert_not_called()
        ts.return_value = WHOIS
        self.assertTrue(allowed(S1))
        for bad in ({}, {"Node": {"StableID": "different", "Addresses": [S1+"/32"]}},
                    {"Node": {"StableID": "paired", "Addresses": [OTHER+"/32"]}}):
            ts.return_value = bad
            self.assertFalse(allowed(S1))
        ts.side_effect = sp.TimeoutExpired("whois", 3)
        self.assertFalse(allowed(S1))
        server.remote = None
        self.assertFalse(allowed(S1))
        server.server_address = (WIFI, 28761)
        self.assertFalse(allowed(S1))
        self.assertFalse(allowed("8.8.8.8"))
        self.assertTrue(allowed("192.168.3.9"))
        server.server_address = (USB, 28761)
        self.assertFalse(allowed(WIFI))
        self.assertTrue(allowed(USB))

    @patch("bridge.threading.Thread")
    @patch("bridge.Server")
    @patch("bridge.Remote.active")
    @patch("bridge.hosts")
    def test_rebind_after_login_and_network_change(self, hosts, active, server, thread):
        listeners = {}
        app = Mock()
        server.side_effect = lambda *a: Mock()
        hosts.return_value = [USB]
        active.return_value = None
        refresh(app, listeners)
        usb = listeners[USB]
        self.assertEqual(list(listeners), [USB])
        active.return_value = POLICY
        hosts.return_value = [USB, WIFI]
        refresh(app, listeners)
        self.assertIs(usb, listeners[USB])
        wifi, remote = listeners[WIFI], listeners[MAC]
        self.assertEqual(remote.remote, POLICY)
        self.assertEqual(remote.lan, [WIFI])
        hosts.return_value = [USB, "10.1.2.3"]
        refresh(app, listeners)
        wifi.shutdown.assert_called_once()
        wifi.server_close.assert_called_once()
        self.assertEqual(remote.lan, ["10.1.2.3"])
        active.return_value = None
        refresh(app, listeners)
        self.assertIs(remote.retired, True)
        remote.shutdown.assert_called_once()
        self.assertEqual(set(listeners), {USB, "10.1.2.3"})

    def test_busy_includes_waiting_tasks(self):
        board = Mock(lock=threading.Lock(), tasks={1: Task(1, finished=5)})
        self.assertFalse(TaskBoard.busy(board))
        board.tasks[2] = Task(2, phase="等待授权")
        self.assertTrue(TaskBoard.busy(board))
