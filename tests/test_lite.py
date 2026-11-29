#!/usr/bin/env python3
"""Run with python3 tests/test_lite.py (uses BusyBox ash when available)."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "ZapretManager_Lite.sh"
SHELL = ["busybox", "ash"] if shutil.which("busybox") else ["sh"]


class LiteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.init = root / "init.d"
        self.config = root / "config"
        self.bin = root / "bin"
        self.log = root / "calls"
        for path in (self.init, self.config, self.bin):
            path.mkdir()
        self.script = root / "zms-lite"
        self.script.write_text(SOURCE.read_text(encoding="utf-8")
                               .replace("/etc/init.d/", f"{self.init}/")
                               .replace("/etc/config/", f"{self.config}/"),
                               encoding="utf-8")
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}",
                        TEST_LOG=str(self.log))

    @staticmethod
    def executable(path, body):
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def mock_service(self, name):
        self.executable(self.init / name, """\
printf '%s %s\\n' "${0##*/}" "$*" >> "$TEST_LOG"
case "$1" in
    status) echo 'mock status'; exit 3 ;;
    restart) exit 7 ;;
esac
""")

    def run_lite(self, *args, data=""):
        return subprocess.run([*SHELL, str(self.script), *args], input=data,
                              capture_output=True, text=True, timeout=5, env=self.env)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_help_and_menu_exit_do_not_touch_services(self):
        self.mock_service("zapret")
        self.assertIn("zms-lite", self.run_lite("--help").stdout)
        self.assertEqual(self.run_lite("menu", data="1\n\nq\n").returncode, 0)
        self.assertEqual(self.run_lite("menu").returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_missing_service_and_invalid_arguments(self):
        self.mock_service("zapret")
        self.assertEqual(self.run_lite("doh", "start").returncode, 1)
        self.assertEqual(self.run_lite("../../zapret", "start").returncode, 2)
        self.assertEqual(self.run_lite("zapret", "reload; exit 0").returncode, 2)
        self.assertEqual(self.run_lite("zapret", "start", "extra").returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_native_actions_and_failure_code(self):
        self.mock_service("zapret")
        self.mock_service("zapret2")
        self.mock_service("https-dns-proxy")
        self.assertEqual(self.run_lite("zapret", "start").returncode, 0)
        self.assertEqual(self.run_lite("zapret2", "disable").returncode, 0)
        self.assertEqual(self.run_lite("doh", "restart").returncode, 7)
        self.assertEqual(self.calls(), ["zapret start", "zapret2 disable", "https-dns-proxy restart"])

    def test_status_reports_absent_services_and_native_exit_code(self):
        self.mock_service("zapret")
        result = self.run_lite("status")
        self.assertEqual(result.returncode, 0)
        self.assertIn("mock status", result.stdout)
        self.assertIn("status: 3", result.stdout)
        self.assertIn("zapret2: не установлен", result.stdout)
        self.assertEqual(self.calls(), ["zapret enabled", "zapret status"])

    def test_edit_does_not_restart_or_create_config(self):
        self.mock_service("https-dns-proxy")
        self.executable(self.bin / "vi", 'printf "vi %s\\n" "$*" >> "$TEST_LOG"\n')
        self.assertEqual(self.run_lite("doh", "edit").returncode, 1)
        config = self.config / "https-dns-proxy"
        self.assertFalse(config.exists())
        self.assertEqual(self.calls(), [])
        config.touch()
        self.assertEqual(self.run_lite("doh", "edit").returncode, 0)
        self.assertEqual(self.calls(), [f"vi {config}"])

    def test_menu_routes_actions_and_continues_after_failure(self):
        self.mock_service("zapret")
        self.mock_service("https-dns-proxy")
        result = self.run_lite("menu", data="1\n4\n3\n5\nq\n")
        self.assertEqual(result.returncode, 0)
        self.assertIn("7", result.stderr)
        self.assertEqual(self.calls(), ["zapret restart", "https-dns-proxy enable"])


if __name__ == "__main__":
    unittest.main()
