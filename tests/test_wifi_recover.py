import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).parent.parent / "pi" / "modpi-wifi-recover.sh"

FAKES = {
    "nmcli": '''case "$*" in
  *GENERAL.STATE*) echo "$(cat "$T/state") (x)";;
  *IP4.GATEWAY*) echo 192.0.2.1;;
  *"connection show"*) printf 'yes:802-11-wireless:-10:spare\\nno:802-11-wireless:50:off\\nyes:tun:0:vpn\\nyes:802-11-wireless:0:home\\n';;
  *"connection up"*) echo "up $6" >> "$T/calls"; [ "$6" = "$(cat "$T/works")" ];;
esac''',
    "ping": 'exit "$(cat "$T/ping")"',
    "systemctl": 'echo "systemctl $*" >> "$T/calls"',
    "sync": "exit 0",
}


class WifiRecoverTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.t = Path(tmp.name)
        (self.t / "bin").mkdir()
        for name, body in FAKES.items():
            path = self.t / "bin" / name
            path.write_text("#!/bin/sh\n" + body + "\n")
            path.chmod(0o755)
        self.put(state="30", ping="0", works="home")

    def put(self, **values):
        for name, value in values.items():
            (self.t / name).write_text(value)

    def run_at(self, uptime):
        self.put(uptime="%d.50 1.00\n" % uptime, calls="")
        env = dict(os.environ, T=str(self.t), PATH="%s:%s" % (self.t / "bin", os.environ["PATH"]),
                   WIFI_RUN=str(self.t / "run"), WIFI_KEEP=str(self.t / "keep"),
                   WIFI_UPTIME=str(self.t / "uptime"))
        done = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return (self.t / "calls").read_text().split("\n")[:-1]

    def test_healthy_does_nothing(self):
        self.put(state="100")
        self.assertEqual(self.run_at(500), [])

    def test_disconnected_joins_best_profile_first(self):
        self.assertEqual(self.run_at(120), ["up home"])

    def test_falls_back_to_the_next_profile_and_skips_manual_ones(self):
        self.put(works="spare")
        self.assertEqual(self.run_at(120), ["up home", "up spare"])

    def test_connected_but_router_silent_counts_as_down(self):
        self.put(state="100", ping="1")
        self.assertEqual(self.run_at(120), ["up home"])

    def test_escalates_then_waits_six_hours_between_restarts(self):
        self.put(works="none")
        self.assertEqual(self.run_at(100), ["up home", "up spare"])
        self.assertEqual(self.run_at(700), ["systemctl restart NetworkManager"])
        self.assertEqual(self.run_at(820), ["up home", "up spare"])
        self.assertEqual(self.run_at(1300), ["systemctl restart NetworkManager"])
        self.assertEqual(self.run_at(1900), ["systemctl reboot"])
        for f in (self.t / "run").iterdir():  # /run is empty after a restart
            f.unlink()
        self.run_at(100)
        self.assertNotIn("systemctl reboot", self.run_at(2000))
        self.assertEqual(self.run_at(21700), ["systemctl reboot"])

    def test_recovery_clears_the_restart_limit(self):
        self.put(works="none")
        self.run_at(100)
        self.run_at(1900)
        self.put(state="100")
        self.assertEqual(self.run_at(2000), [])
        self.assertFalse((self.t / "keep" / "restarted").exists())
        self.assertFalse((self.t / "run" / "since").exists())


if __name__ == "__main__":
    unittest.main()
