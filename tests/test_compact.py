#!/usr/bin/env python3
"""Test the embedded compact WARP control functions without modifying the host network."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


INSTALLER = (Path(__file__).resolve().parents[1] / "ZapretManager_LuCI.sh").read_text()
SHELL = ["busybox", "ash"] if shutil.which("busybox") else ["sh"]
WARP = INSTALLER[INSTALLER.index("# Compact mode owns only"):INSTALLER.index("\nawg_action() {\n")]
AWG = INSTALLER.split('mod/awg.sh" << \'ZM_INSTALLER_EOF\'\n', 1)[1].split("\nZM_INSTALLER_EOF\n", 1)[0]


class CompactTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "calls"
        self.run = self.root / "run"
        self.run.mkdir()
        (self.root / "compact").touch()
        self.driver = self.root / "driver.sh"

    def process(self, command, *args):
        self.driver.write_text(WARP + r'''
root="${0%/*}"
_zml_run="$root/run"
_zml_flag="$root/compact"
_zml_owned() { [ ! -f "$root/foreign" ]; }
_zml_probe() { [ -f "$root/healthy" ]; }
_zml_native_v6() { [ -f "$root/v6" ]; }
_zml_link_exists() { [ -f "$root/link" ]; }
_zml_zapret_running() { [ ! -f "$root/zapret_stopped" ]; }
_zml_start_zapret() { echo 'zapret start' >> "$root/calls"; }
_zml_cron_ready() { [ ! -f "$root/no_cron" ]; }
_test_running() { [ -f "$root/testing" ]; }
_awg_installed() { return 0; }
_awg_proto_ok() { return 0; }
_awg_valid_ep() { case "$1" in test.example:2408) return 0;; *) return 1;; esac; }
fw4() { :; }
uci() { :; }
ifup() { echo "ifup $1" >> "$root/calls"; touch "$root/link"; }
ifdown() {
    echo "ifdown $1" >> "$root/calls"
    [ ! -f "$root/cannot_stop" ] || return 1
    rm -f "$root/link"
}
logger() { :; }
sleep() { :; }
do_awg_create() { echo "import $1 $2 $3 $5" >> "$root/calls"; }
''' + "\n" + re.search(r"^_awg_conf_kv\(\) \{.*?^\}", AWG, re.M | re.S)[0] + "\n"
            + next(line for line in INSTALLER.splitlines() if line.startswith("_awg_cv() {")) + "\n"
            + command)
        env = os.environ.copy()
        # command -v must find a real program even in shells that distinguish functions.
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        (bindir / "fw4").touch(mode=0o755)
        env["PATH"] = str(bindir) + ":" + env["PATH"]
        return subprocess.run([*SHELL, str(self.driver), *args], capture_output=True,
                              env=env, text=True, timeout=5)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def action(self, name, arg=""):
        return self.process('_zml_action "$@"\n', name, arg)

    def set_active(self):
        (self.run / "active").touch()
        (self.root / "link").touch()

    def test_up_checks_cron_and_ongoing_strategy_test(self):
        for reason in ("no_cron", "testing", "v6"):
            with self.subTest(reason=reason):
                marker = self.root / reason
                marker.touch()
                result = self.action("lite_up")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("error", json.loads(result.stdout))
                self.assertFalse((self.run / "active").exists())
                marker.unlink()
        self.assertEqual(self.calls(), [])

    def test_failed_start_restores_direct_route(self):
        result = self.action("lite_up")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls(), ["ifup zmwarplite", "ifdown zmwarplite"])
        self.assertEqual((self.run / "state").read_text().strip(), "fallback")
        self.assertFalse((self.run / "active").exists())
        self.assertFalse((self.run / "lock").exists())

    def test_two_misses_then_fallback_and_restart_zapret_if_needed(self):
        self.set_active()
        (self.root / "zapret_stopped").touch()
        self.action("lite_tick").check_returncode()
        self.assertEqual(self.calls(), [])
        (self.root / "healthy").touch()
        self.action("lite_tick").check_returncode()
        self.assertFalse((self.run / "miss").exists())
        (self.root / "healthy").unlink()
        self.action("lite_tick").check_returncode()
        self.action("lite_tick").check_returncode()
        self.assertEqual(self.calls(), ["ifdown zmwarplite", "zapret start"])
        self.assertFalse((self.run / "active").exists())
        self.assertEqual(json.loads(self.action("lite_status").stdout)["state"], "fallback")

    def test_teardown_failure_keeps_marker_for_retry(self):
        self.set_active()
        (self.root / "cannot_stop").touch()
        self.action("lite_tick")
        self.action("lite_tick")
        self.assertTrue((self.run / "active").exists())
        (self.root / "cannot_stop").unlink()
        (self.root / "healthy").touch()
        self.action("lite_tick").check_returncode()
        self.assertFalse((self.run / "active").exists())
        self.assertEqual(self.calls(), ["ifdown zmwarplite", "ifdown zmwarplite"])

    def test_successful_activation_and_manual_off(self):
        (self.root / "healthy").touch()
        self.action("lite_up").check_returncode()
        self.assertEqual(json.loads(self.action("lite_status").stdout)["state"], "on")
        self.action("lite_down").check_returncode()
        self.assertEqual(json.loads(self.action("lite_status").stdout)["state"], "off")

    def test_import_stays_off_validates_input_and_cleans_up_keys(self):
        key = "A" * 43 + "="
        conf = (f"[Interface]\r\nPrivateKey = {key}\r\nAddress = 10.0.0.2/32, fd00::2/128\r\n"
                f"Jc = 4\r\n[Peer]\r\nPublicKey = {key}\r\n"
                "AllowedIPs = 0.0.0.0/0, ::/0\r\nEndpoint = test.example:2408\r\n")
        for bad in (conf + "\n[Peer]\n", conf.replace("0.0.0.0/0", "10.0.0.0/24"), "a" * 8193):
            self.assertNotEqual(self.action("lite_import", bad).returncode, 0)
        self.assertEqual(self.calls(), [])
        result = self.action("lite_import", conf)
        result.check_returncode()
        self.assertNotIn(key, result.stdout + result.stderr)
        self.assertEqual(self.calls(), ["import zmwarplite 1 1 1"])
        self.assertEqual(list(self.run.iterdir()), [self.run / "state"])
        (self.root / "foreign").touch()
        self.process('uci() { echo amneziawg; }; _zml_action "$@"\n', "lite_import", conf)
        self.assertEqual(len(self.calls()), 1)

    def test_probe_rejects_a_working_direct_wan(self):
        self.root.joinpath("realprobe").write_text(re.search(
            r"^_zml_probe\(\) \{.*?^\}", WARP, re.M | re.S)[0] + "\n")
        script = r'''
. "$root/realprobe"
ifstatus() { echo ok; }
jsonfilter() {
    cat >/dev/null
    case "$2" in '@.up') echo true ;; '@.l3_device') echo zmwarplite ;; esac
}
ip() { echo "1.1.1.1 dev $1 src 192.0.2.1"; }
ping() { echo ping >> "$root/calls"; }
nft() { :; }
_zml_probe
'''
        # A WAN route must fail before ping; an apparently healthy WAN can't stand in for WARP.
        result = self.process(script.replace("dev $1", "dev wan"))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls(), [])
        self.process(script.replace("dev $1", "dev zmwarplite")).check_returncode()
        self.assertEqual(self.calls(), ["ping"])

    def test_compact_assets_are_valid(self):
        menu = INSTALLER.split("<< 'ZM_COMPACT_MENU'\n", 1)[1].split("\nZM_COMPACT_MENU\n", 1)[0]
        self.assertEqual([key.split("/")[-1] for key in json.loads(menu)],
                         ["zapret-manager", "strategy", "doh", "awg"])
        subprocess.run([*SHELL, "-n"], input=AWG, text=True, check=True)
        if shutil.which("node"):
            view = INSTALLER.split("<< 'ZM_COMPACT_VIEW'\n", 1)[1].split("\nZM_COMPACT_VIEW\n", 1)[0]
            subprocess.run(["node", "-e", "new Function(require('fs').readFileSync(0, 'utf8'))"],
                           input=view, text=True, check=True)


if __name__ == "__main__":
    unittest.main()
