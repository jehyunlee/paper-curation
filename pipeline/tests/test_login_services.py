"""Exercise login registration in a temporary directory without launching services."""
import io
import os
from pathlib import Path
import plistlib
import signal
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

from scripts import login_services as svc


class LoginServicesTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.login = self.root / "LaunchAgents" / f"{svc.LABEL}.plist"
        self.enterContext(patch.object(svc, "LOGIN", self.login))
        self.loaded = self.enterContext(patch.object(svc, "loaded", return_value=False))
        self.launch = self.enterContext(patch.object(svc, "launch"))
        self.spawn = self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected process")))
        self.kill = self.enterContext(patch("os.kill", side_effect=AssertionError("unexpected signal")))

    def test_login_job_opens_local_terminal_command_once_in_background(self):
        command = Path(__file__).resolve().parents[2] / "scripts" / "login_services.command"
        self.assertTrue(command.is_file())
        self.assertEqual(svc.job(), {
            "Label": svc.LABEL,
            "RunAtLoad": True,
            "LimitLoadToSessionType": "Aqua",
            "ProgramArguments": ["/usr/bin/open", "-g", "-b", "com.apple.Terminal", str(command)],
        })

    @patch("sys.stderr", new_callable=io.StringIO)
    def test_starts_are_independent_and_preserve_review_preferences(self, _stderr):
        for review, kg, expected in (
            ("running", "running", {"review": "running", "kg": "running"}),
            ("paused", "running", {"review": "paused", "kg": "running"}),
            ("disabled", "occupied", {"review": "disabled", "kg": "occupied"}),
            (OSError(), "running", {"review": "failed", "kg": "running"}),
            ("running", OSError(), {"review": "running", "kg": "failed"}),
        ):
            with (
                self.subTest(expected=expected),
                patch.object(svc, "start_review", side_effect=[review]) as start_review,
                patch.object(svc, "start_kg", side_effect=[kg]) as start_kg,
            ):
                self.assertEqual(svc.start_services(), expected)
                start_review.assert_called_once()
                start_kg.assert_called_once()

    def test_existing_listener_is_never_replaced(self):
        for status in ("running", "occupied", "legacy"):
            with self.subTest(status=status), patch.object(svc, "probe", return_value=status) as probe:
                self.assertEqual(svc.start_kg(), status)
                probe.assert_called_once()
        self.spawn.assert_not_called()
        self.kill.assert_not_called()
        self.launch.assert_not_called()

    def restart_mocks(self, probes, *outputs):
        self.kill.side_effect = None
        self.enterContext(patch.object(svc, "probe", side_effect=probes))
        self.enterContext(patch("time.sleep"))
        self.inspect = self.enterContext(patch("subprocess.run", side_effect=[
            SimpleNamespace(stdout=output) for output in outputs]))
        self.start = self.enterContext(patch.object(svc, "start_kg", return_value="running"))

    def test_restart_kg_cli_checks_idle_listener_twice_then_waits_to_start_only_kg(self):
        uid = os.getuid()
        sockets = f"p4321\nu{uid}\nf5\nn127.0.0.1:8888\nTST=LISTEN\n"
        for script in (f"-B {svc.ROOT}/kg/serve.py", f"{svc.ROOT}/kg/serve.py", "kg/serve.py"):
            checks = [sockets, f"  {uid} /usr/bin/python3.12 {script} --port 8888\n"]
            if script == "kg/serve.py":
                checks.append(f"p4321\nfcwd\nn{svc.ROOT}\n")
            self.restart_mocks(["running", "running", "running", "stopped"], *checks, *checks)
            with (
                self.subTest(script=script),
                patch("sys.argv", ["login_services.py", "restart-kg"]),
                patch("sys.stdout", new_callable=io.StringIO) as output,
                patch.object(svc, "start_review") as review,
            ):
                self.assertEqual(svc.main(), 0)
                self.assertEqual(output.getvalue(), "KG=running\n")
                review.assert_not_called()
                self.assertEqual(self.inspect.call_count, 2 * len(checks))
                self.assertEqual(self.inspect.call_args_list[0].args[0][0], "/usr/sbin/lsof")
                self.assertIn("-iTCP:8888", self.inspect.call_args_list[0].args[0])
                self.assertEqual(self.inspect.call_args_list[1].args[0][0], "/bin/ps")
                self.kill.assert_called_once_with(4321, signal.SIGTERM)
                self.kill.reset_mock()
                self.start.assert_called_once()

    def test_restart_starts_stopped_kg_and_never_signals_other_servers(self):
        for initial in ("stopped", "legacy", "occupied", "failed"):
            self.restart_mocks([initial])
            with self.subTest(status=initial):
                self.assertEqual(svc.restart_kg(), "running" if initial == "stopped" else initial)
                self.assertEqual(self.start.call_count, int(initial == "stopped"))
                self.inspect.assert_not_called()
                self.kill.assert_not_called()

    def test_restart_refuses_unverified_busy_or_changing_process(self):
        uid = os.getuid()
        sockets = f"p4321\nu{uid}\nf5\nn127.0.0.1:8888\nTST=LISTEN\n"
        command = f"{uid} /usr/bin/python {svc.ROOT}/kg/serve.py --port 8888"
        busy = "f9\nn127.0.0.1:8888->127.0.0.1:43210\nTST=ESTABLISHED\n"
        for checks in (
            [""], [sockets * 2], [sockets + busy],
            [sockets.replace("127.0.0.1", "*")], [sockets.replace(f"u{uid}", f"u{uid+1}")],
            [sockets, command.replace(str(uid), str(uid+1), 1)],
            [sockets, command.replace(str(svc.ROOT), "/another")],
            [sockets, command + " --probe"], [sockets, command.replace("python ", "python -c ")],
            [sockets, f"{uid} python kg/serve.py", "p4321\nfcwd\nn/another\n"],
            [sockets, command, sockets + busy],
            [sockets, command, sockets.replace("4321", "4322"), command],
        ):
            self.restart_mocks(["running", "running"], *checks)
            with self.subTest(checks=checks), self.assertRaises(ValueError):
                svc.restart_kg()
            self.kill.assert_not_called()
            self.start.assert_not_called()
        self.restart_mocks(["running", "legacy"], sockets, command)
        with self.assertRaises(ValueError):
            svc.restart_kg()
        self.kill.assert_not_called()
        self.start.assert_not_called()

    def test_restart_timeout_never_escalates_or_starts_another_listener(self):
        self.restart_mocks(["running"] * 30)
        with patch.object(svc, "_idle_kg_pid", return_value=4321), self.assertRaises(RuntimeError):
            svc.restart_kg()
        self.kill.assert_called_once_with(4321, signal.SIGTERM)
        self.start.assert_not_called()

    def test_stopped_kg_refreshes_rechecks_and_starts_once(self):
        self.spawn.side_effect = None
        with (
            patch.object(svc, "ROOT", self.root),
            patch.dict(os.environ, {}, clear=True),
            patch.object(svc, "probe", side_effect=["stopped", "stopped", "running"]) as probe,
            patch("subprocess.run") as refresh,
            patch("time.sleep"),
        ):
            self.assertEqual(svc.start_kg(), "running")
        self.assertEqual(probe.call_count, 3)
        refresh.assert_called_once()
        self.assertEqual(refresh.call_args.args[0][-2:],
                         [str(self.root / "kg/build_knowledge_graph.py"), "--refresh"])
        self.assertTrue(refresh.call_args.kwargs["check"])
        self.spawn.assert_called_once()
        self.assertEqual(self.spawn.call_args.args[0][-3:],
                         [str(self.root / "kg/serve.py"), "--port", "8888"])
        self.assertTrue(self.spawn.call_args.kwargs["start_new_session"])

    def test_install_and_uninstall_only_manage_own_plist(self):
        self.login.parent.mkdir()
        other = self.login.with_name("other.plist")
        other.write_bytes(b"unrelated")
        svc.install()
        self.assertEqual(plistlib.loads(self.login.read_bytes()), svc.job())
        self.loaded.return_value = True
        svc.install()
        self.assertEqual(set(self.login.parent.iterdir()), {self.login, other})
        svc.uninstall()
        self.assertEqual(self.launch.call_args_list, [
            call("bootstrap", svc.DOMAIN, str(self.login)),
            call("kickstart", svc.SERVICE),
            call("bootout", svc.SERVICE),
        ])
        self.assertEqual(list(self.login.parent.iterdir()), [other])
        self.assertEqual(other.read_bytes(), b"unrelated")

    def test_failed_bootstrap_rolls_back_only_new_plist(self):
        self.launch.side_effect = OSError("mock bootstrap failed")
        with self.assertRaises(OSError):
            svc.install()
        self.assertFalse(self.login.exists())
        original = plistlib.dumps(svc.job())
        self.login.write_bytes(original)
        with self.assertRaises(OSError):
            svc.install()
        self.assertEqual(self.login.read_bytes(), original)

    def test_foreign_plist_is_never_replaced_or_unloaded(self):
        self.login.parent.mkdir()
        foreign = plistlib.dumps({"Label": svc.LABEL, "ProgramArguments": ["/bin/false"]})
        self.login.write_bytes(foreign)
        self.loaded.return_value = True
        for action in (svc.install, svc.uninstall):
            with self.subTest(action=action.__name__):
                with self.assertRaises(ValueError):
                    action()
                self.assertEqual(self.login.read_bytes(), foreign)
                self.launch.assert_not_called()

    def test_symlink_is_refused_even_when_target_matches_job(self):
        self.login.parent.mkdir()
        target = self.root / "elsewhere.plist"
        original = plistlib.dumps(svc.job())
        target.write_bytes(original)
        self.login.symlink_to(target)
        self.loaded.return_value = True
        for action in (svc.install, svc.uninstall):
            with self.subTest(action=action.__name__):
                with self.assertRaises(ValueError):
                    action()
                self.assertTrue(self.login.is_symlink())
                self.assertEqual(target.read_bytes(), original)
                self.launch.assert_not_called()
