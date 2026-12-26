import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = (Path(__file__).parents[1]
          / "plugins/low-power-work/skills/low-power-work/scripts/low_power.py")
spec = importlib.util.spec_from_file_location("low_power", SCRIPT)
lp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lp)

DATE = "Sat Dec 26 14:00:00 2026"
ORIGINAL = {
    "Battery Power": {"lowpowermode": 1, "displaysleep": 120},
    "AC Power": {"lowpowermode": 0, "displaysleep": 0},
}


class FakeMac:
    """Answers the commands the tool runs and records the changes."""

    def __init__(self):
        self.settings = json.loads(json.dumps(ORIGINAL))
        self.password = True
        self.cwd = "/Users/me/project"
        self.simulators = {"UDID-1": "iPhone 17"}
        self.slow = set()
        self.reopened = []
        me = os.getpid()
        self.procs = {
            10: (1, DATE, "/Applications/Claude.app/Contents/MacOS/Claude"),
            20: (10, DATE, "/opt/My Apps/claude.app/Contents/MacOS/claude"),
            21: (20, DATE, "/bin/zsh"),
            22: (21, DATE, "/usr/local/bin/node"),
            30: (10, DATE, "/usr/local/bin/claude"),
            31: (30, DATE, "/usr/local/bin/node"),
            me: (30, DATE, "/usr/bin/python3"),
            40: (1, DATE, "/Applications/Google Drive.app/Contents/MacOS/Google Drive"),
            50: (1, DATE, "/usr/bin/node"),
        }

    def run(self, cmd, timeout=60):
        name = os.path.basename(cmd[0])
        if name == "ps" and "-axo" in cmd:
            return 0, "\n".join(f"{p} {a} {b} {c}" for p, (a, b, c) in self.procs.items())
        if name == "ps":
            return 0, "/usr/bin/caffeinate\n" if cmd[-1] == "777" else ""
        if name == "pmset":
            return 0, "".join(
                f"{source}:\n Sleep On Power Button 1\n"
                + "".join(f" {k}   {v}\n" for k, v in values.items())
                for source, values in self.settings.items())
        if name == "taskpolicy":
            (self.slow.add if cmd[1] == "-b" else self.slow.discard)(int(cmd[3]))
            return 0, ""
        if name == "sudo":
            return 1, ""
        if name == "osascript" and "pmset" in cmd[2]:
            if self.password:
                self.apply(cmd[2].split('"')[1].split()[1:])
            return (0 if self.password else 1), ""
        if name == "osascript":
            del self.procs[40]
            return 0, ""
        if name == "open":
            self.reopened.append(cmd[-1])
            return 0, ""
        if name == "lsof":
            return 0, f"p20\nn{self.cwd}\n"
        if name == "xcrun" and "shutdown" in cmd:
            del self.simulators[cmd[-1]]
            return 0, ""
        if name == "xcrun":
            return 0, json.dumps({"devices": {"iOS": [
                {"udid": u, "name": n} for u, n in self.simulators.items()]}})
        return (0, "") if name == "xcode-select" else (1, "")

    def apply(self, words):
        flags = {flag: source for source, flag in lp.SOURCES.items()}
        while words:
            if words[0] in flags:
                source = flags[words.pop(0)]
            key, value = words.pop(0), words.pop(0)
            self.settings[source][key] = int(value)


class LowPowerTest(unittest.TestCase):
    def setUp(self):
        self.mac = FakeMac()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name) / "nested/state.json"
        self.kill = mock.Mock()
        for patch in (
            mock.patch.object(lp, "run", self.mac.run),
            mock.patch.object(lp, "STATE_FILE", self.state),
            mock.patch.object(lp.subprocess, "Popen", return_value=mock.Mock(pid=777)),
            mock.patch.object(lp.os, "kill", self.kill),
            mock.patch.object(lp.sys, "platform", "darwin"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def call(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = lp.main(list(args))
        return code, out.getvalue()

    def test_on_then_off_restores_everything(self):
        self.assertEqual(self.call("on")[0], 0)
        self.assertEqual(self.mac.settings["AC Power"], {"lowpowermode": 1, "displaysleep": 2})
        self.assertNotIn(40, self.mac.procs)
        self.assertEqual(self.mac.simulators, {})
        code, out = self.call("off")
        self.assertEqual(code, 0)
        self.assertIn("Simulators left off: iPhone 17", out)
        self.assertEqual(self.mac.settings, ORIGINAL)
        self.assertEqual(self.mac.slow, set())
        self.assertEqual(self.mac.reopened, ["Google Drive"])
        self.kill.assert_called_once_with(777, lp.signal.SIGTERM)
        self.assertFalse(self.state.exists())

    def test_slows_only_other_agents_and_their_children(self):
        self.call("on")
        # Not the desktop app, the calling session or unrelated processes.
        self.assertEqual(self.mac.slow, {20, 21, 22})

    def test_running_on_twice_keeps_original_settings(self):
        self.call("on")
        self.call("on")
        self.call("off")
        self.assertEqual(self.mac.settings, ORIGINAL)
        self.assertEqual(self.mac.reopened, ["Google Drive"])

    def test_off_restores_later_children_and_orphans(self):
        self.call("on")
        self.mac.procs[23] = (21, DATE, "/bin/sleep")
        self.mac.procs[22] = (1, DATE, "/usr/local/bin/node")
        self.mac.slow.add(23)
        self.call("off")
        self.assertEqual(self.mac.slow, set())

    def test_off_ignores_a_reused_pid(self):
        self.call("on")
        self.mac.procs[22] = (1, "Sun Dec 27 09:00:00 2026", "/bin/other")
        self.call("off")
        self.assertIn(22, self.mac.slow)

    def test_cancelled_password_is_reported_and_off_can_be_retried(self):
        self.mac.password = False
        code, out = self.call("on")
        self.assertEqual(code, 1)
        self.assertIn("NOT changed", out)
        self.mac.password = True
        self.call("on")
        self.mac.password = False
        self.assertEqual(self.call("off")[0], 1)
        self.assertTrue(self.state.exists())
        self.mac.password = True
        self.assertEqual(self.call("off")[0], 0)
        self.assertEqual(self.mac.settings, ORIGINAL)

    def test_keep_flags(self):
        self.call("on", "--keep-speed", "--keep-apps", "--keep-simulators")
        self.assertEqual(self.mac.slow, set())
        self.assertIn(40, self.mac.procs)
        self.assertTrue(self.mac.simulators)

    def test_sync_app_stays_when_agent_uses_cloud_folder(self):
        self.mac.cwd = "/Users/me/Library/CloudStorage/GoogleDrive-me/project"
        self.call("on")
        self.assertIn(40, self.mac.procs)

    def test_shorter_display_sleep_is_kept(self):
        self.mac.settings["AC Power"]["displaysleep"] = 1
        self.call("on")
        self.assertEqual(self.mac.settings["AC Power"]["displaysleep"], 1)

    def test_notified_sessions_are_listed_by_off(self):
        self.assertEqual(self.call("notified", "a")[0], 1)
        self.call("on")
        self.call("notified", "b", "a")
        self.assertIn("Sessions to tell: a b", self.call("off")[1])

    def test_off_without_on_changes_nothing(self):
        self.assertEqual(self.call("off")[0], 0)
        self.assertEqual(self.mac.settings, ORIGINAL)

    def test_status_works_without_battery_data(self):
        code, out = self.call("status")
        self.assertEqual(code, 0)
        self.assertIn("not reported by this Mac", out)


if __name__ == "__main__":
    unittest.main()
