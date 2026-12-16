"""Exercise the Android handoff script in a shell with fake device commands."""
from pathlib import Path
import subprocess
import unittest

SCRIPT = (Path(__file__).resolve().parents[1] / "keys" / "assets" / "keys.sh").read_text()
PRELUDE = r"""
id() { echo 0; }
getprop() { echo "S1 AI Recorder"; }
cmd() { echo "$HOME_APP/.Launcher"; }
am() { echo "AM:$*" >&2; ALREADY=true; }
dumpsys() {
    case "$1" in
      package) echo "User 0: installed=true stopped=$ALREADY enabled=0" ;;
      activity) echo "ACTIVITY MANAGER SERVICES"; echo "isForeground=$BUSY" ;;
      audio) printf 'RecordActivityMonitor dump time: test\n%s\nEvent logs:\n' "$MIC" ;;
      window) echo "mCurrentFocus=Window{u0 $FOCUS/$FULL.MainActivity}" ;;
    esac
}
"""


class HandoverTest(unittest.TestCase):
    def simulate(self, signal="take\n", **overrides):
        env = dict(HOME_APP="com.ioslauncher.pro", BUSY="false", MIC="", ALREADY="false",
                   FOCUS="io.github.sep1107.s1voice", FULL="io.github.sep1107.s1voice")
        env.update(overrides)
        script = PRELUDE + SCRIPT.replace("/system/bin:/system/xbin", "/usr/bin:/bin")
        process = subprocess.run(["/bin/bash", "-c", script], text=True, env=env,
                                 input=signal, capture_output=True, timeout=3)
        return process.stdout, process.stderr

    def test_disconnect_restores(self):
        output, calls = self.simulate()
        self.assertIn("TAKEN", output)
        self.assertIn("force-stop --user 0 com.sogou.iot.b1pro.launcher", calls)
        self.assertEqual(calls.count("RELEASE_KEYS"), 1)

    def test_busy_or_unfocused_never_stops(self):
        for condition in (dict(BUSY="true"), dict(MIC="active recording"),
                          dict(FOCUS="other"), dict(HOME_APP="other")):
            with self.subTest(condition=condition):
                output, calls = self.simulate(**condition)
                self.assertNotIn("TAKEN", output)
                self.assertNotIn("AM:", calls)

    def test_early_disconnect(self):
        _, calls = self.simulate(signal="")
        self.assertNotIn("AM:", calls)

    def test_previous_usb_pause(self):
        output, calls = self.simulate(ALREADY="true")
        self.assertIn("TAKEN", output)
        self.assertNotIn("force-stop", calls)
        self.assertIn("RELEASE_KEYS", calls)
