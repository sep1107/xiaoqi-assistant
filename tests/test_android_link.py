"""Run the S1 route selection code on a host JDK, without a device or network."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "android" / "Routes.java"
JDK = Path(os.environ.get("JAVA_HOME", "/opt/homebrew/opt/openjdk@17")) / "bin"


class AndroidLinkTest(unittest.TestCase):
    def test_routes_and_heartbeat(self):
        javac = JDK / "javac" if (JDK / "javac").is_file() else shutil.which("javac")
        java = JDK / "java" if (JDK / "java").is_file() else shutil.which("java")
        if not javac or not java:
            self.skipTest("JDK unavailable")
        with tempfile.TemporaryDirectory() as out:
            runner = Path(out) / "CheckRoutes.java"
            runner.write_text(r"""
package io.github.sep1107.s1voice;

import java.util.*;
import java.util.concurrent.*;

class CheckRoutes {
    public static void main(String[] args) throws InterruptedException {
        BlockingQueue<String> pcm = new ArrayBlockingQueue<>(1);
        pcm.add("pcm");
        Heartbeat beat = new Heartbeat(System.nanoTime() - TimeUnit.SECONDS.toNanos(6));
        assert beat.next(pcm).equals("{\"type\":\"ping\"}");
        assert beat.next(pcm).equals("pcm");
        assert pcm.isEmpty();

        String usb = "127.0.0.1", home = "192.168.3.8", newLan = "10.1.1.8", remote = "100.72.5.8";
        List<String> none = Collections.emptyList(), paired = Arrays.asList(usb, home, home);
        assert new ArrayList<>(Routes.ordered(none, paired, "")).equals(Arrays.asList(home, usb));
        assert new ArrayList<>(Routes.ordered(Arrays.asList(newLan, home, "100.75.1.2", "8.8.8.8"),
            paired, remote)).equals(Arrays.asList(newLan, home, usb, remote));
        assert Routes.ordered(Arrays.asList(newLan), none, remote).equals(Collections.singleton(remote));
        assert Routes.lan(Arrays.asList(newLan), Arrays.asList(usb)).equals(Collections.singleton(newLan));
        assert Routes.lan(Arrays.asList(home), Arrays.asList(usb)).equals(Collections.singleton(home));
        assert Routes.ordered(none, Arrays.asList(remote, "127.0.0.2"), "10.1.1.2").isEmpty();
        assert Routes.label(home, "local").equals("局域网");
        assert Routes.label(usb, "").equals("USB");
        assert Routes.label(remote, "remote").equals("远程");
        String prefix = "fd7a:115c:a1e0:", v6 = prefix + ":abcd:1234";
        assert Routes.label(v6, "remote").equals("远程");
        assert Routes.ordered(Arrays.asList(newLan), none, v6).equals(Collections.singleton(v6));
        assert new ArrayList<>(Routes.ordered(Arrays.asList(v6), paired, v6)).equals(Arrays.asList(home, usb, v6));
        for (String valid : Arrays.asList(":", ":1", "1::", "1:2::3:4", "1:2:3:4:5", "ffff:ffff:ffff:ffff:ffff"))
            assert Routes.kind(prefix + valid).equals("remote") : valid;
        for (String bad : Arrays.asList("", "1", "1:2:3:4", "1:2:3:4:5:6", "1:2::3:4:5", ":1::2",
                "::", "::1", ":1:", ":12345", ":g", ":1%wlan0", ":1/128", ":1 ", ":ffff:100.64.0.1",
                ":1.example", ":1:2:3:4:5", "1:2:3:4:5:", ":1#x"))
            assert Routes.kind(prefix + bad).isEmpty() : bad;
        for (String bad : Arrays.asList("fd7a:115c:a1e1::1", "fe80::1", "2001:db8::1", "["+v6+"]", "::ffff:100.64.0.1"))
            assert Routes.ordered(none, none, bad).isEmpty() : bad;
        assert Routes.kind("172.16.0.1").equals("local") && Routes.kind("172.31.0.1").equals("local");
        assert Routes.kind("100.64.0.1").equals("remote") && Routes.kind("100.127.0.1").equals("remote");
        for (String invalid : Arrays.asList("172.15.0.1", "172.32.0.1", "100.63.0.1", "100.128.0.1",
                "100.70.1.256", "100.070.1.2", "10.1.1.", "10.1.2.3.", "localhost", "::1", ""))
            assert Routes.kind(invalid).isEmpty() : invalid;
        try {
            Routes.label(remote, "local");
            throw new AssertionError("route mismatch accepted");
        } catch (IllegalArgumentException expected) {}
    }
}
""")
            subprocess.run([javac, "-encoding", "UTF-8", "-d", out, SOURCE,
                            SOURCE.with_name("Heartbeat.java"), runner], check=True)
            subprocess.run([java, "-ea", "-cp", out, "io.github.sep1107.s1voice.CheckRoutes"], check=True)
