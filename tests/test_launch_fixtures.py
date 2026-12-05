"""Fixture tests for plugin/core dispatch and launcher boundaries."""
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import herdr_cowbell as hm  # noqa: E402

SHIM = ROOT / "bin" / "cowbell"


def fake_cowbell(directory: Path, version: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    exe = directory / "cowbell"
    exe.write_text(
        f'#!/bin/sh\nif [ "$1" = "--version" ]; then echo "cowbell {version}"; '
        f'else echo "FAKE-CORE {version} $@"; fi\n'
    )
    exe.chmod(0o755)
    return exe


def run_shim(*args, path: str, shim: Path = SHIM, env_extra=None):
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("HERDR_", "COWBELL_"))
    }
    env.update({"PATH": path, **(env_extra or {})})
    return subprocess.run(
        [str(shim), *args], capture_output=True, text=True, env=env, timeout=60
    )


class Exec(Exception):
    pass


class HerdrError(Exception):
    pass


class StubCore:
    HerdrError = HerdrError

    def __init__(self):
        self.main_calls = []
        self.herdr_calls = []
        self.raise_herdr_error = False

    def main(self, argv):
        self.main_calls.append(argv)
        return 0

    def herdr(self, *args, **kwargs):
        self.herdr_calls.append((args, kwargs))
        if self.raise_herdr_error:
            raise HerdrError("fixture failure")

    def server_up(self):
        return False

    def herdr_pane_cwd(self, pane_id):
        raise AssertionError(f"unexpected pane lookup: {pane_id}")


class LaunchRouting(unittest.TestCase):
    def run_main_with_choice(self, argv, chosen):
        stub = StubCore()
        exec_calls = []

        def execv(path, args):
            exec_calls.append((path, args))
            raise Exec()

        with (
            mock.patch.object(hm, "choose_core", return_value=chosen) as choose,
            mock.patch.object(hm.os, "execv", side_effect=execv) as exec_mock,
            mock.patch.object(hm, "core", return_value=stub),
        ):
            if chosen is not None:
                with self.assertRaises(Exec):
                    hm.main(argv)
                self.assertEqual(exec_calls, [(chosen, [chosen, *argv])])
                self.assertEqual(stub.main_calls, [])
                exec_mock.assert_called_once()
            else:
                self.assertEqual(hm.main(argv), 0)
                self.assertEqual(stub.main_calls, [argv])
                self.assertEqual(exec_calls, [])
                exec_mock.assert_not_called()
        choose.assert_called_once_with()
        return stub

    def test_regular_core_commands_route_to_selected_or_vendored_core(self):
        for argv in (
            ["picker"],
            ["status"],
            [],
            ["--version"],
            ["identity", "stamp"],
            ["identity", "sync"],
        ):
            for chosen in ("/fake/newer/cowbell", None):
                with self.subTest(argv=argv, chosen=chosen):
                    self.run_main_with_choice(argv, chosen)

    def test_adopt_routes_to_selected_or_vendored_core(self):
        """FINDING: module docstring (herdr_cowbell.py:12-13) says plugin commands always use the vendored core; adopt is a plugin command but follows choose_core."""
        for chosen in ("/fake/newer/cowbell", None):
            with self.subTest(chosen=chosen):
                stub = StubCore()
                exec_calls = []

                def execv(path, args):
                    exec_calls.append((path, args))
                    raise Exec()

                with (
                    mock.patch.object(hm, "choose_core", return_value=chosen) as choose,
                    mock.patch.object(hm.os, "execv", side_effect=execv) as exec_mock,
                    mock.patch.object(hm, "core", return_value=stub),
                ):
                    if chosen is not None:
                        with self.assertRaises(Exec):
                            hm.main(["adopt", "seat-1"])
                        self.assertEqual(
                            exec_calls,
                            [(chosen, [chosen, "adopt", "seat-1"])],
                        )
                        self.assertEqual(stub.main_calls, [])
                        exec_mock.assert_called_once()
                    else:
                        self.assertEqual(hm.main(["adopt", "seat-1"]), 0)
                        self.assertEqual(stub.main_calls, [["adopt", "seat-1"]])
                        self.assertEqual(exec_calls, [])
                        exec_mock.assert_not_called()
                choose.assert_called_once_with()

    def test_open_uses_vendored_core_and_forwards_context(self):
        ctx = {
            "workspace_id": "w1",
            "focused_pane_id": "w1:p1",
            "focused_pane_cwd": "/tmp/proj",
        }
        stub = StubCore()
        with (
            mock.patch.dict(
                os.environ,
                {"HERDR_PLUGIN_CONTEXT_JSON": json.dumps(ctx)},
                clear=True,
            ),
            mock.patch.object(hm, "choose_core") as choose,
            mock.patch.object(hm.os, "execv") as execv,
            mock.patch.object(hm, "core", return_value=stub),
        ):
            self.assertEqual(hm.main(["open"]), 0)
        choose.assert_not_called()
        execv.assert_not_called()
        expected = (
            "plugin",
            "pane",
            "open",
            "--plugin",
            "herdr-cowbell",
            "--entrypoint",
            "picker",
            "--focus",
            "--env",
            "COWBELL_CTX=" + json.dumps(ctx),
            "--env",
            "COWBELL_MODE=tab",
            "--cwd",
            "/tmp/proj",
        )
        self.assertEqual(stub.herdr_calls, [(expected, {})])

    def test_open_herdr_error_returns_one(self):
        stub = StubCore()
        stub.raise_herdr_error = True
        with (
            mock.patch.dict(
                os.environ,
                {
                    "HERDR_PLUGIN_CONTEXT_JSON": json.dumps(
                        {
                            "workspace_id": "w1",
                            "focused_pane_id": "w1:p1",
                            "focused_pane_cwd": "/tmp/proj",
                        }
                    )
                },
                clear=True,
            ),
            mock.patch.object(hm, "choose_core") as choose,
            mock.patch.object(hm.os, "execv") as execv,
            mock.patch.object(hm, "core", return_value=stub),
        ):
            self.assertEqual(hm.main(["open"]), 1)
        choose.assert_not_called()
        execv.assert_not_called()
        self.assertEqual(len(stub.herdr_calls), 1)

    def test_plugin_utility_commands_stay_vendored(self):
        for argv in (["keys", "install"], ["doctor"], ["import-seats"]):
            with self.subTest(argv=argv):
                stub = StubCore()
                with (
                    mock.patch.object(hm, "choose_core") as choose,
                    mock.patch.object(hm.os, "execv") as execv,
                    mock.patch.object(hm, "core", return_value=stub),
                    mock.patch.object(hm, "cmd_keys", return_value=0) as keys,
                    mock.patch.object(hm, "cmd_doctor", return_value=0) as doctor,
                    mock.patch.object(hm, "import_seats", return_value=0) as import_seats,
                ):
                    self.assertEqual(hm.main(argv), 0)
                choose.assert_not_called()
                execv.assert_not_called()
                if argv[0] == "keys":
                    keys.assert_called_once_with("install")
                    doctor.assert_not_called()
                    import_seats.assert_not_called()
                elif argv[0] == "doctor":
                    doctor.assert_called_once_with()
                    keys.assert_not_called()
                    import_seats.assert_not_called()
                else:
                    import_seats.assert_called_once_with()
                    keys.assert_not_called()
                    doctor.assert_not_called()

    def test_stop_without_server_returns_two_without_routing(self):
        stub = StubCore()
        with (
            mock.patch.object(hm, "choose_core") as choose,
            mock.patch.object(hm.os, "execv") as execv,
            mock.patch.object(hm, "core", return_value=stub),
        ):
            self.assertEqual(hm.main(["stop", "x"]), 2)
        choose.assert_not_called()
        execv.assert_not_called()

    def test_popup_manifest_routes_picker_through_core(self):
        """FINDING: open always runs vendored, but the popup it opens runs `cowbell picker`, which follows choose_core — one gesture can span two cores; COWBELL_CTX/COWBELL_MODE must stay compatible across versions."""
        manifest = tomllib.loads((ROOT / "herdr-plugin.toml").read_text())
        picker = next(pane for pane in manifest["panes"] if pane["id"] == "picker")
        self.assertEqual(picker["command"], ["./bin/cowbell", "picker"])
        self.assertEqual(picker["placement"], "popup")
        self.assertNotIn("picker", hm.PLUGIN_COMMANDS)
        args = hm.picker_open_args({})
        self.assertEqual(args[args.index("--entrypoint") + 1], picker["id"])

    def test_shim_end_to_end_uses_newer_path_core_for_adopt_and_picker(self):
        with tempfile.TemporaryDirectory() as tmp:
            newer = fake_cowbell(Path(tmp) / "new", "99.0.0")
            path = f"{newer.parent}:/usr/bin:/bin"
            adopt = run_shim("adopt", "seat-1", path=path)
            self.assertEqual(adopt.returncode, 0, adopt.stderr)
            self.assertIn("FAKE-CORE 99.0.0 adopt seat-1", adopt.stdout)
            picker = run_shim("picker", path=path)
            self.assertEqual(picker.returncode, 0, picker.stderr)
            self.assertIn("FAKE-CORE 99.0.0 picker", picker.stdout)
