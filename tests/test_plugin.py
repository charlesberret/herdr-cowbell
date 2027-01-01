"""herdr-cowbell packaging: manifest, vendored core, which core runs, a fresh checkout, the plugin commands.

Core behaviour is tested in the cowbell tree; these tests only cover what this plugin adds.
The vendored herdr raise is pinned here: a place with unix_user must pane-run agent-run.
"""
import atexit
import contextlib
import io
import json
import os
import pwd
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import herdr_cowbell as hm  # noqa: E402

SHIM = ROOT / "bin" / "cowbell"

# The shim tests pin PATH to /usr/bin:/bin, where python3 may be older than 3.11.
# Put the interpreter running these tests first, alone in its own directory.
_PY_DIR = tempfile.mkdtemp(prefix="herdr-cowbell-py-")
os.symlink(sys.executable, os.path.join(_PY_DIR, "python3"))
atexit.register(shutil.rmtree, _PY_DIR, True)


def fake_cowbell(directory: Path, version: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    exe = directory / "cowbell"
    exe.write_text(f'#!/bin/sh\nif [ "$1" = "--version" ]; then echo "cowbell {version}"; else echo "FAKE-CORE {version} $@"; fi\n')
    exe.chmod(0o755)
    return exe


def run_shim(*args, path: str, shim: Path = SHIM, env_extra=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "COWBELL_"))}
    env.update({"PATH": f"{_PY_DIR}:{path}", **(env_extra or {})})
    return subprocess.run([str(shim), *args], capture_output=True, text=True, env=env, timeout=60)


class Packaging(unittest.TestCase):
    def test_manifest_commands_go_through_the_shim(self):
        m = tomllib.loads((ROOT / "herdr-plugin.toml").read_text())
        commands = (
            [a["command"] for a in m["actions"]]
            + [p["command"] for p in m["panes"]]
            + [s["command"] for s in m.get("startup", [])]
            + [e["command"] for e in m.get("events", [])]
        )
        self.assertTrue(commands)
        self.assertTrue(all(c[0] == "./bin/cowbell" for c in commands))
        self.assertEqual({c[1] for c in commands}, {"open", "adopt", "keys", "picker", "identity", "font"})
        self.assertEqual(
            m["startup"],
            [
                {"command": ["./bin/cowbell", "keys", "ensure"]},
                {"command": ["./bin/cowbell", "identity", "stamp"]},
            ],
        )
        self.assertEqual(
            [(e["on"], e["command"]) for e in m.get("events", [])],
            [
                ("pane.agent_detected", ["./bin/cowbell", "identity", "sync"]),
                ("pane.exited", ["./bin/cowbell", "identity", "sync"]),
                ("pane.agent_status_changed", ["./bin/cowbell", "identity", "sync"]),
            ],
        )
        picker = next(p for p in m["panes"] if p["id"] == "picker")
        self.assertEqual(picker["title"], "\u2800\u2800cowbell")

    def test_vendored_core_is_pinned_and_clean(self):
        text = (ROOT / "vendor" / "cowbell.py").read_text()
        for name in ("keys_install_text", "def cmd_open", "picker_open_args", "def import_seats"):
            self.assertNotIn(name, text)
        self.assertIn("def unix_confine(", text)
        self.assertIn("unix_confine(cat, root, base, h=h)", text)
        pin = json.loads((ROOT / "vendor" / "VENDORED.json").read_text())
        version = ".".join(map(str, hm.vendored_version()))
        self.assertEqual(pin["version"], version)
        self.assertEqual(tomllib.loads((ROOT / "herdr-plugin.toml").read_text())["version"], version)
        self.assertFalse(pin["dirty"])

    def test_seed_is_the_vendored_one(self):
        self.assertEqual((ROOT / "harnesses.toml").resolve(), (ROOT / "vendor" / "harnesses.toml").resolve())
        self.assertEqual(tomllib.loads((ROOT / "harnesses.toml").read_text())["schema"], 1)

    def test_no_core_copy_outside_vendor(self):
        self.assertFalse((ROOT / "cowbell.py").exists())

    def test_claude_dir_is_gitignored(self):
        gi = (ROOT / ".gitignore").read_text()
        self.assertIn(".claude/", gi)

    def test_picker_strings_stay_off_the_install_path(self):
        text = (ROOT / "herdr_cowbell.py").read_text()
        for needle in ("plugin install", "pipx", "uv tool", "brew", "awesome-herdr"):
            self.assertNotIn(needle, text)

    def test_readme_lede_installs_without_teaching_internals(self):
        lede = "\n".join((ROOT / "README.md").read_text().splitlines()[:40]).lower()
        self.assertIn("herdr plugin install", lede)
        self.assertIn("install-keys", lede)
        self.assertIn("python 3.11", lede)
        for word in ("harness", "lane", "constitution"):
            self.assertNotIn(word, lede)
        self.assertNotIn("pip install cowbell", (ROOT / "README.md").read_text())


class WhichCore(unittest.TestCase):
    """A cowbell on PATH at least as new as the vendored core wins; otherwise the vendored core runs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.vendored = ".".join(map(str, hm.vendored_version()))

    def tearDown(self):
        self.tmp.cleanup()

    def test_newer_path_cowbell_wins(self):
        fake_cowbell(self.base / "new", "99.0.0")
        out = run_shim("--version", path=f"{self.base / 'new'}:/usr/bin:/bin")
        self.assertEqual(out.stdout.strip(), "cowbell 99.0.0")
        self.assertIn("FAKE-CORE 99.0.0 picker", run_shim("picker", path=f"{self.base / 'new'}:/usr/bin:/bin").stdout)

    def test_equal_path_cowbell_wins(self):
        # an equal-version PATH cowbell wins only when it is provably the same code —
        # here a tree launcher whose sibling cowbell.py is the vendored file, byte for byte
        tree = self.base / "tree"
        exe = fake_cowbell(tree / "bin", self.vendored)
        shutil.copy2(ROOT / "vendor" / "cowbell.py", tree / "cowbell.py")
        self.assertIn("FAKE-CORE", run_shim("status", path=f"{tree / 'bin'}:/usr/bin:/bin").stdout)
        self.assertEqual(hm.choose_core({"PATH": f"{tree / 'bin'}:/usr/bin:/bin"}), str(exe))

    def test_older_path_cowbell_loses(self):
        fake_cowbell(self.base / "old", "0.0.1")
        out = run_shim("--version", path=f"{self.base / 'old'}:/usr/bin:/bin")
        self.assertEqual(out.stdout.strip(), f"cowbell {self.vendored}")

    def test_no_path_cowbell_runs_vendored(self):
        self.assertEqual(run_shim("--version", path="/usr/bin:/bin").stdout.strip(), f"cowbell {self.vendored}")

    def test_equal_version_divergent_bytes_never_leaves_vendor(self):
        """A same-version PATH core whose code differs is a divergent core —
        every command stays vendored, readers and occupancy writers alike."""
        fake_cowbell(self.base / "same", self.vendored)
        env = {"PATH": f"{self.base / 'same'}:/usr/bin:/bin"}
        for cmd in ("identity", "reconcile", "status", "picker", "enter"):
            self.assertIsNone(hm.choose_core(env), cmd)
        out = run_shim("status", path=env["PATH"])
        self.assertNotIn("FAKE-CORE", out.stdout)

    def test_strictly_newer_path_takes_occupancy_commands(self):
        exe = fake_cowbell(self.base / "new", "99.0.0")
        env = {"PATH": f"{self.base / 'new'}:/usr/bin:/bin"}
        self.assertEqual(hm.choose_core(env), str(exe))

    def test_the_shim_itself_on_path_is_not_a_core(self):
        out = run_shim("--version", path=f"{SHIM.parent}:/usr/bin:/bin")
        self.assertEqual(out.stdout.strip(), f"cowbell {self.vendored}")

    def test_plugin_commands_never_leave_for_path(self):
        fake_cowbell(self.base / "new", "99.0.0")
        out = run_shim("keys", "install", path=f"{self.base / 'new'}:/usr/bin:/bin",
                       env_extra={"HOME": str(self.base)})
        self.assertNotIn("FAKE-CORE", out.stdout)
        self.assertIn("prefix+c", (self.base / ".config" / "herdr" / "config.toml").read_text())


class FreshCheckout(unittest.TestCase):
    """What `herdr plugin install` clones must run with no pip or venv: stdlib only."""

    def test_copy_of_tracked_files_runs_status(self):
        files = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--cached", "--others", "--exclude-standard"],
                               capture_output=True, text=True, check=True).stdout.split()
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "herdr-cowbell"
            for f in files:
                src = ROOT / f
                if not src.exists() and not src.is_symlink():
                    continue  # deleted in the working tree
                (dest / f).parent.mkdir(parents=True, exist_ok=True)
                if src.is_symlink():
                    os.symlink(os.readlink(src), dest / f)
                else:
                    shutil.copy2(src, dest / f)
            base = Path(tmp)
            env = {"HERDR_BIN_PATH": str(base / "no-herdr"), "HERDR_SOCKET_PATH": str(base / "no.sock"),
                   "COWBELL_MODE": "here", "COWBELL_CONFIG_DIR": str(base / "cfg"),
                   "COWBELL_STATE_DIR": str(base / "state"), "HOME": str(base)}
            out = run_shim("status", path="/usr/bin:/bin", shim=dest / "bin" / "cowbell", env_extra=env)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("cowbell", out.stdout)
            self.assertTrue((base / "cfg" / "harnesses.toml").exists())   # seeded from the vendored seed


BASE_CONFIG = """onboarding = false

[ui]
status_indicators = "symbols"

[theme]
name = "tokyo-night"

# herdr-seats: enter a named sitting
[[keys.command]]
key = "prefix+shift+s"
type = "plugin_action"
command = "herdr-seats.picker"
description = "enter a seat"
"""


class Keys(unittest.TestCase):
    def test_install_places_keys_table_before_array_and_is_idempotent(self):
        once = hm.keys_install_text(BASE_CONFIG)
        self.assertEqual(once, hm.keys_install_text(once))
        keys_at = once.index("[keys]")
        self.assertLess(keys_at, once.index("[[keys.command]]"))         # TOML: table before array-of-tables
        self.assertIn('new_tab = ""  # cowbell', once)
        self.assertIn('command = "herdr-cowbell.open"', once)
        self.assertIn("herdr-seats.picker", once)                        # existing binding untouched
        import tomllib
        parsed = tomllib.loads(once)
        self.assertEqual(parsed["keys"]["new_tab"], "")
        self.assertEqual([c["command"] for c in parsed["keys"]["command"]], ["herdr-seats.picker", "herdr-cowbell.open"])

    def test_uninstall_restores_original(self):
        self.assertEqual(hm.keys_uninstall_text(hm.keys_install_text(BASE_CONFIG)).strip(), BASE_CONFIG.strip())

    def test_existing_new_tab_is_saved_and_restored(self):
        cfg = "[keys]\nnew_tab = \"prefix+t\"\nsplit = \"prefix+v\"\n"
        inst = hm.keys_install_text(cfg)
        self.assertIn('# cowbell saved: new_tab = "prefix+t"', inst)
        self.assertIn('new_tab = ""  # cowbell', inst)
        self.assertEqual(hm.keys_uninstall_text(inst).strip(), cfg.strip())

    def test_empty_config(self):
        inst = hm.keys_install_text("")
        import tomllib
        parsed = tomllib.loads(inst)
        self.assertEqual(parsed["keys"]["new_tab"], "")
        self.assertEqual(parsed["keys"]["command"][0]["key"], "prefix+c")

    def test_live_like_keys_table_without_new_tab(self):
        cfg = (
            "[keys]\n"
            "\n"
            "[[keys.command]]\n"
            'key = "prefix+shift+r"\n'
            'type = "plugin_action"\n'
            'command = "herdr-agent-quota.refresh"\n'
        )
        inst = hm.keys_install_text(cfg)
        parsed = tomllib.loads(inst)
        self.assertEqual(parsed["keys"]["new_tab"], "")
        self.assertEqual(
            [c["command"] for c in parsed["keys"]["command"]],
            ["herdr-agent-quota.refresh", "herdr-cowbell.open"],
        )

    def test_ensure_without_claim_leaves_config_alone(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        cfg = base / "config.toml"
        cfg.write_text("[keys]\n", encoding="utf-8")
        claim = base / "prefix-c.claimed"
        hm.cmd_keys("ensure", cfg, claim=claim)
        self.assertEqual(cfg.read_text(encoding="utf-8"), "[keys]\n")
        self.assertFalse(claim.exists())

    def test_install_claims_and_ensure_reasserts_after_wipe(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        cfg = base / "config.toml"
        cfg.write_text("[theme]\nname = \"tokyo-night\"\n\n[keys]\n", encoding="utf-8")
        claim = base / "prefix-c.claimed"
        hm.cmd_keys("install", cfg, claim=claim)
        self.assertTrue(claim.is_file())
        self.assertIn("herdr-cowbell.open", cfg.read_text(encoding="utf-8"))
        # herdr upgrade rewrote config.toml and dropped [keys] entirely
        cfg.write_text("[theme]\nname = \"tokyo-night\"\n", encoding="utf-8")
        hm.cmd_keys("ensure", cfg, claim=claim)
        text = cfg.read_text(encoding="utf-8")
        self.assertIn("herdr-cowbell.open", text)
        self.assertIn('new_tab = ""  # cowbell', text)
        parsed = tomllib.loads(text)
        self.assertEqual(parsed["keys"]["new_tab"], "")
        self.assertEqual(parsed["keys"]["command"][0]["command"], "herdr-cowbell.open")

    def test_uninstall_releases_the_claim(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        cfg = base / "config.toml"
        cfg.write_text(BASE_CONFIG, encoding="utf-8")
        claim = base / "prefix-c.claimed"
        hm.cmd_keys("install", cfg, claim=claim)
        hm.cmd_keys("uninstall", cfg, claim=claim)
        self.assertFalse(claim.exists())
        self.assertNotIn("herdr-cowbell.open", cfg.read_text(encoding="utf-8"))
        hm.cmd_keys("ensure", cfg, claim=claim)
        self.assertNotIn("herdr-cowbell.open", cfg.read_text(encoding="utf-8"))

    def test_unknown_keys_action_errors(self):
        with self.assertRaises(SystemExit) as ctx:
            hm.cmd_keys("clobber")
        self.assertIn("unknown action", str(ctx.exception))


class OpenCtx(unittest.TestCase):
    def test_strips_to_caller_keys_and_fills_herdr_env(self):
        env = {
            "HERDR_PLUGIN_CONTEXT_JSON": json.dumps({
                "workspace_id": "wY", "focused_pane_id": "wY:pA",
                "focused_pane_cwd": "/tmp/proj", "selected_text": "noise",
            }),
        }
        ctx = hm.invocation_ctx(env)
        self.assertEqual(ctx["workspace_id"], "wY")
        self.assertEqual(ctx["focused_pane_cwd"], "/tmp/proj")
        self.assertNotIn("selected_text", ctx)
        args = hm.picker_open_args(ctx)
        self.assertIn("--cwd", args)
        self.assertEqual(args[args.index("--cwd") + 1], "/tmp/proj")
        self.assertIn("COWBELL_CTX=" + json.dumps(ctx), args)

    def test_cli_herdr_env_without_plugin_json(self):
        ctx = hm.invocation_ctx({
            "HERDR_WORKSPACE_ID": "w1", "HERDR_TAB_ID": "w1:t1",
            "HERDR_PANE_ID": "w1:p1", "HERDR_PLUGIN_CONTEXT_JSON": "",
        })
        self.assertEqual(ctx["workspace_id"], "w1")
        self.assertEqual(ctx["focused_pane_id"], "w1:p1")
        # no pane get: cwd hole is left empty (picker --cwd omitted)
        self.assertNotIn("focused_pane_cwd", ctx)
        self.assertNotIn("--cwd", hm.picker_open_args(ctx))


class VendoredUnixConfine(unittest.TestCase):
    """A herdr raise in a place with unix_user runs agent-run.

    `herdr agent start` launches as the server uid, so the vendored core
    sends `pane run` of `agent-run <uid> -- <wall> -- <cmd>`, and refuses
    when agent-run is not on PATH (no `sudo -u` fallback). The tab command
    is not the caller's.

    `cowbell adopt` only records a pane that is already running. It cannot
    change that pane's uid, and it does not re-exec.
    """

    PROFILE = "/etc/cowbell-test-wall.json"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "proj"
        self.root.mkdir()
        self._saved = {
            "PATH": os.environ.get("PATH"),
            "COWBELL_CONFIG_DIR": os.environ.get("COWBELL_CONFIG_DIR"),
            "COWBELL_STATE_DIR": os.environ.get("COWBELL_STATE_DIR"),
        }
        os.environ["COWBELL_CONFIG_DIR"] = str(self.base / "cfg")
        os.environ["COWBELL_STATE_DIR"] = str(self.base / "state")
        self.addCleanup(self._restore_env)
        self.me = pwd.getpwuid(os.geteuid()).pw_name
        self.other = self._other_user()

    def _restore_env(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _other_user(self) -> str:
        for name in ("nobody", "daemon"):
            try:
                if pwd.getpwnam(name).pw_uid != os.geteuid():
                    return name
            except KeyError:
                continue
        for entry in pwd.getpwall():
            if entry.pw_uid != os.geteuid() and entry.pw_name:
                return entry.pw_name
        self.skipTest("no other unix account on this host")

    def _bin(self, name: str) -> Path:
        bin_dir = self.base / "bin"
        bin_dir.mkdir(exist_ok=True)
        exe = bin_dir / name
        exe.write_text("#!/bin/sh\nexit 0\n")
        exe.chmod(0o755)
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{self._saved['PATH'] or ''}"
        return exe

    def _agent_run(self) -> Path:
        return self._bin("agent-run")

    def _raise(self, unix_user: str, wall: bool = True) -> list[tuple]:
        cb = hm.core()
        calls: list[tuple] = []

        def fake_herdr(*args, expect_json=True, **_kw):
            calls.append(args)
            if args[:2] == ("tab", "create"):
                return {
                    "root_pane": {"pane_id": "w1:p1", "tab_id": "w1:t1", "workspace_id": "w1"},
                    "tab": {"tab_id": "w1:t1", "workspace_id": "w1"},
                }
            if args[:2] == ("pane", "process-info"):
                return {"process_info": {"foreground_processes": [{"name": "bash"}]}}
            if args[:2] == ("agent", "start"):
                return {"agent": {"agent_session": {"value": "sess-1"}}}
            return {}

        harness = {"id": "claude", "kind": "claude", "models": [], "resume": []}
        # The core fails closed: a drop to another account needs a wall. The fixture names
        # one; its root-ownership check is stubbed, since a test cannot install a root file.
        cat = {
            "places": {"lab": {"cwd": str(self.root), "unix_user": unix_user,
                               **({"nono_profile": self.PROFILE} if wall else {})}},
            "harness": [harness],
            "defaults": {},
            "lanes": {},
        }
        ctx = cb.Ctx(workspace_id="w1", cwd=str(self.root), mode="tab",
                     live=cb.LiveSource(), launch=cb.HerdrLaunch())
        with mock.patch.object(cb, "herdr", fake_herdr), \
             mock.patch.object(cb, "_wall_file_problem", lambda _p: ""):
            pane = ctx.launch.start(cat, harness, "lab-claude", str(self.root), ctx)
        self.assertEqual(pane["pane_id"], "w1:p1")
        return calls

    def _pane_run(self, calls: list[tuple]) -> list[str]:
        runs = [c for c in calls if c[:3] == ("pane", "run", "w1:p1")]
        self.assertEqual(len(runs), 1, calls)
        # The core prefixes a `cd -P <root> && [ "$(pwd -P)" = <root> ] &&` guard; the launch
        # itself is the last `&&` segment.
        return shlex.split(runs[0][3].split(" && ")[-1])

    def test_herdr_raise_with_unix_user_runs_agent_run(self):
        exe = self._agent_run()
        nono = self._bin("nono")
        calls = self._raise(self.other)
        self.assertFalse([c for c in calls if c[:2] == ("agent", "start")])
        parts = self._pane_run(calls)
        self.assertEqual(parts[:4], [str(exe), self.other, "--", str(nono)])
        self.assertEqual(parts[parts.index("--profile") + 1], self.PROFILE)
        self.assertEqual(parts[-2:], ["--", "claude"])
        creates = [c for c in calls if c[:2] == ("tab", "create")]
        self.assertEqual(creates[0][creates[0].index("--cwd") + 1], str(self.root))

    def test_herdr_raise_without_agent_run_refuses(self):
        # No sudo -u fallback: it would skip agent-run's checks.
        self._bin("nono")
        os.environ["PATH"] = f"{self.base / 'bin'}{os.pathsep}/usr/bin:/bin"
        with self.assertRaises(SystemExit) as caught:
            self._raise(self.other)
        self.assertIn("agent-run", str(caught.exception))

    def test_same_uid_stays_on_agent_start(self):
        self._agent_run()
        calls = self._raise(self.me, wall=False)
        self.assertFalse([c for c in calls if c[:2] == ("pane", "run")])
        starts = [c for c in calls if c[:2] == ("agent", "start")]
        self.assertEqual(starts[0][2], "lab-claude")
        self.assertIn("claude", starts[0])

    def test_adopt_does_not_reexec(self):
        import inspect
        src = inspect.getsource(hm.core().cmd_adopt)
        self.assertNotIn("unix_confine", src)
        self.assertNotIn("agent-run", src)


class Doctor(unittest.TestCase):
    """The manifest's declared surface is checked against the live schema."""

    @staticmethod
    def _run(argv, **_):
        if argv[1] == "status":
            return subprocess.CompletedProcess(argv, 0, "server:\n  status: running\n  version: 0.9.1\n", "")
        return subprocess.CompletedProcess(argv, 0, "{}", "")

    @staticmethod
    def _schema(rename=None):
        names = ["pane.agent_detected", "pane.exited", "pane.agent_status_changed", "popup", *hm.CTX_KEYS]
        names = [rename.get(n, n) for n in names] if rename else names
        return {"consts": names}

    @staticmethod
    def _snap(agents=None):
        if agents is None:
            agents = [{"display_agent": "\U000f4036"}]
        return {"result": {"snapshot": {"agents": agents}}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config_dir = Path(self.tmp.name) / "cowbell"

    def tearDown(self):
        self.tmp.cleanup()

    def _doctor(self, schema_doc=None, snapshot=None, claimed=True, run=None, read_snapshot=False):
        """Run doctor with the claim path in a temp dir. claimed=True points it at an
        existing temp file; claimed=False leaves the temp claim path absent."""
        buf = io.StringIO()
        if claimed:
            self.claim_path = Path(self.tmp.name) / "existing-claim"
            self.claim_path.write_text("")
        else:
            self.claim_path = Path(self.tmp.name) / "absent-claim"
        claim_patch = mock.patch.object(hm, "keys_claim_path", return_value=self.claim_path)
        with contextlib.redirect_stdout(buf), claim_patch, \
             mock.patch.dict(os.environ, {"COWBELL_CONFIG_DIR": str(self.config_dir)}), \
             mock.patch.object(hm, "write_keys_claim", side_effect=AssertionError("doctor wrote the claim")), \
             mock.patch.object(hm, "cmd_keys", side_effect=AssertionError("doctor ran keys")), \
             mock.patch.object(hm, "_reload_config_after_ensure", side_effect=AssertionError("doctor reloaded")):
            if not read_snapshot and snapshot is None:
                snapshot = self._snap()
            rc = hm.cmd_doctor(run=run or self._run, schema_doc=schema_doc or self._schema(),
                               snapshot=snapshot)
        return rc, buf.getvalue()

    def _line(self, out, marker):
        lines = [ln for ln in out.splitlines() if marker in ln]
        self.assertEqual(len(lines), 1, out)
        return lines[0]

    def test_green_on_a_faithful_schema(self):
        rc, out = self._doctor()
        self.assertEqual(rc, 0)
        self.assertIn("pass  event pane.agent_detected", out)
        self.assertNotIn("FAIL", out)

    def test_a_renamed_event_fails_by_name(self):
        rc, out = self._doctor(schema_doc=self._schema({"pane.agent_detected": "pane.agent_seen"}))
        self.assertEqual(rc, 1)
        self.assertIn("FAIL  event pane.agent_detected", out)

    def test_missing_claim_passes_and_says_install_keys_was_never_run(self):
        rc, out = self._doctor(claimed=False)
        self.assertEqual(rc, 0, out)
        line = self._line(out, "keys.ensure")
        self.assertTrue(line.startswith("pass  "), line)
        self.assertIn("install-keys was never run", line)
        self.assertIn("ensure leaves prefix+c alone", line)
        self.assertNotIn("FAIL", out)
        self.assertFalse(self.claim_path.exists())
        self.assertFalse(self.config_dir.exists())

    def test_existing_claim_still_passes(self):
        rc, out = self._doctor()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._line(out, "keys.ensure"), "pass  startup keys.ensure answered (claim file)")

    def test_empty_agent_list_passes_identity(self):
        rc, out = self._doctor(snapshot=self._snap(agents=[]))
        self.assertEqual(rc, 0, out)
        line = self._line(out, "identity.stamp")
        self.assertTrue(line.startswith("pass  "), line)
        self.assertIn("nothing is live to stamp", line)
        self.assertNotIn("FAIL", out)

    def test_agents_without_a_glyph_fail_identity(self):
        rc, out = self._doctor(snapshot=self._snap(agents=[{"agent": "claude"}, {"display_agent": ""}]))
        self.assertEqual(rc, 1, out)
        self.assertTrue(self._line(out, "identity.stamp").startswith("FAIL  "), out)

    def test_snapshot_timeout_fails_identity(self):
        def run(argv, **kw):
            if argv == ["herdr", "api", "snapshot"]:
                raise subprocess.TimeoutExpired(argv, kw.get("timeout", 10))
            return self._run(argv, **kw)

        rc, out = self._doctor(run=run, read_snapshot=True)
        self.assertEqual(rc, 1, out)
        self.assertTrue(self._line(out, "identity.stamp").startswith("FAIL  "), out)
        self.assertNotIn("nothing is live to stamp", out)

    def test_snapshot_nonzero_fails_even_with_a_body(self):
        def run(argv, **kw):
            if argv == ["herdr", "api", "snapshot"]:
                return subprocess.CompletedProcess(argv, 1, stdout='{"result":{"snapshot":{"agents":[]}}}', stderr="")
            return self._run(argv, **kw)

        rc, out = self._doctor(run=run, read_snapshot=True)
        self.assertEqual(rc, 1, out)
        line = self._line(out, "identity.stamp")
        self.assertTrue(line.startswith("FAIL"), out)
        self.assertIn("could not be read", line)
        self.assertNotIn("nothing is live to stamp", out)

    def test_snapshot_unparseable_body_fails(self):
        def run(argv, **kw):
            if argv == ["herdr", "api", "snapshot"]:
                return subprocess.CompletedProcess(argv, 0, stdout="not json", stderr="")
            return self._run(argv, **kw)

        rc, out = self._doctor(run=run, read_snapshot=True)
        self.assertEqual(rc, 1, out)
        line = self._line(out, "identity.stamp")
        self.assertTrue(line.startswith("FAIL"), out)
        self.assertIn("could not be read", line)
        self.assertNotIn("nothing is live to stamp", out)

    def test_snapshot_blank_stdout_fails(self):
        def run(argv, **kw):
            if argv == ["herdr", "api", "snapshot"]:
                return subprocess.CompletedProcess(argv, 0, stdout="  \n", stderr="")
            return self._run(argv, **kw)

        rc, out = self._doctor(run=run, read_snapshot=True)
        self.assertEqual(rc, 1, out)
        line = self._line(out, "identity.stamp")
        self.assertTrue(line.startswith("FAIL"), out)
        self.assertIn("could not be read", line)
        self.assertNotIn("nothing is live to stamp", out)

    def test_snapshot_oserror_fails(self):
        def run(argv, **kw):
            if argv == ["herdr", "api", "snapshot"]:
                raise OSError("herdr api snapshot failed")
            return self._run(argv, **kw)

        rc, out = self._doctor(run=run, read_snapshot=True)
        self.assertEqual(rc, 1, out)
        line = self._line(out, "identity.stamp")
        self.assertTrue(line.startswith("FAIL"), out)
        self.assertIn("could not be read", line)
        self.assertNotIn("nothing is live to stamp", out)

    def test_snapshot_null_inner_fails_instead_of_raising(self):
        rc, out = self._doctor(snapshot={"result": {"snapshot": None}})
        self.assertEqual(rc, 1, out)
        line = self._line(out, "identity.stamp")
        self.assertTrue(line.startswith("FAIL"), out)
        self.assertIn("could not be read", line)
        self.assertNotIn("nothing is live to stamp", out)

    def test_snapshot_truthy_nondict_result_fails_instead_of_raising(self):
        rc, out = self._doctor(snapshot={"result": ["a"]})
        self.assertEqual(rc, 1, out)
        line = self._line(out, "identity.stamp")
        self.assertTrue(line.startswith("FAIL"), out)
        self.assertIn("could not be read", line)
        self.assertNotIn("nothing is live to stamp", out)
        self.assertTrue(str(self.claim_path).startswith(self.tmp.name), self.claim_path)

    def test_snapshot_missing_inner_key_is_an_empty_herd(self):
        rc, out = self._doctor(snapshot={"result": {}})
        self.assertEqual(rc, 0, out)
        self.assertIn("nothing is live to stamp", self._line(out, "identity.stamp"))
        self.assertNotIn("FAIL", out)



class TestDoctorSnapshotShapes(unittest.TestCase):
    """Every snapshot shape is either unreadable (exit 1) or an empty herd (exit 0); none raise."""

    UNREAD = "FAIL  startup identity.stamp: herdr api snapshot could not be read"
    EMPTY = "pass  startup identity.stamp: no agents, nothing is live to stamp"
    GLYPH = {"display_agent": "\U000f4036"}
    NON_DICTS = [("string", "x"), ("number", 3), ("float", 1.5), ("true", True),
                 ("false", False), ("null", None), ("list", [])]

    SHAPES = [
        ("top-level list", [], UNREAD),
        ("top-level string", "x", UNREAD),
        ("top-level number", 3, UNREAD),
        ("top-level bool", True, UNREAD),
        ("empty object", {}, EMPTY),
        ("result empty list", {"result": []}, UNREAD),
        ("result false", {"result": False}, UNREAD),
        ("result null", {"result": None}, UNREAD),
        ("result truthy list", {"result": ["a"]}, UNREAD),
        ("result string", {"result": "x"}, UNREAD),
        ("result number", {"result": 3}, UNREAD),
        ("result missing snapshot key", {"result": {}}, EMPTY),
        ("snapshot list", {"result": {"snapshot": []}}, UNREAD),
        ("snapshot null", {"result": {"snapshot": None}}, UNREAD),
        ("snapshot string", {"result": {"snapshot": "x"}}, UNREAD),
        ("snapshot missing agents key", {"result": {"snapshot": {}}}, EMPTY),
        ("agents empty list", {"result": {"snapshot": {"agents": []}}}, EMPTY),
        ("agents null", {"result": {"snapshot": {"agents": None}}}, UNREAD),
        ("agents false", {"result": {"snapshot": {"agents": False}}}, UNREAD),
        ("agents string", {"result": {"snapshot": {"agents": "x"}}}, UNREAD),
        ("agents number", {"result": {"snapshot": {"agents": 3}}}, UNREAD),
        ("agents true", {"result": {"snapshot": {"agents": True}}}, UNREAD),
        ("agents object", {"result": {"snapshot": {"agents": {"a": 1}}}}, UNREAD),
        ("agents of non-objects", {"result": {"snapshot": {"agents": ["x", 3, None]}}}, UNREAD),
    ]
    for _kind, _bad in NON_DICTS:
        SHAPES.append((f"agents entry {_kind} after a stamped glyph",
                       {"result": {"snapshot": {"agents": [GLYPH, _bad]}}}, UNREAD))
        SHAPES.append((f"agents entry {_kind} before a stamped glyph",
                       {"result": {"snapshot": {"agents": [_bad, GLYPH]}}}, UNREAD))
    del _kind, _bad

    RAW_ONLY = [
        ("raw null", "null", UNREAD),
        ("raw not json", "not json", UNREAD),
        ("raw blank", "  \n", UNREAD),
    ]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.claim_path = Path(self.tmp.name) / "existing-claim"
        self.claim_path.write_text("")

    def _doctor(self, snapshot=None, raw=None):
        def run(argv, **_):
            if argv == ["herdr", "status"]:
                return subprocess.CompletedProcess(argv, 0, "server:\n  status: running\n  version: 0.9.1\n", "")
            if argv == ["herdr", "api", "snapshot"] and raw is not None:
                return subprocess.CompletedProcess(argv, 0, raw, "")
            raise AssertionError(f"unexpected run {argv}")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), \
             mock.patch.object(hm, "keys_claim_path", return_value=self.claim_path), \
             mock.patch.dict(os.environ, {"COWBELL_CONFIG_DIR": str(Path(self.tmp.name) / "cowbell")}), \
             mock.patch.object(hm, "write_keys_claim", side_effect=AssertionError("doctor wrote the claim")), \
             mock.patch.object(hm, "cmd_keys", side_effect=AssertionError("doctor ran keys")), \
             mock.patch.object(hm, "_reload_config_after_ensure", side_effect=AssertionError("doctor reloaded")):
            rc = hm.cmd_doctor(run=run, schema_doc=Doctor._schema(), snapshot=snapshot)
        return rc, buf.getvalue()

    def _check(self, rc, out, expected):
        lines = [ln for ln in out.splitlines() if "identity.stamp" in ln]
        self.assertEqual(lines, [expected], out)
        if expected == self.UNREAD:
            self.assertEqual(rc, 1, out)
        else:
            self.assertEqual(rc, 0, out)
            self.assertNotIn("FAIL", out)

    def test_snapshot_param_shapes(self):
        for name, shape, expected in self.SHAPES:
            with self.subTest(name, shape=shape):
                try:
                    rc, out = self._doctor(snapshot=shape)
                except Exception as e:
                    self.fail(f"cmd_doctor raised {type(e).__name__}: {e}")
                self._check(rc, out, expected)

    def test_raw_json_shapes_through_run(self):
        raws = [(name, json.dumps(shape), expected) for name, shape, expected in self.SHAPES]
        for name, raw, expected in raws + self.RAW_ONLY:
            with self.subTest(name, raw=raw):
                try:
                    rc, out = self._doctor(snapshot=None, raw=raw)
                except Exception as e:
                    self.fail(f"cmd_doctor raised {type(e).__name__}: {e}")
                self._check(rc, out, expected)


class ImportSeats(unittest.TestCase):
    """Seats are validated before they join the roster — malformed input reports per row."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.seats = Path(self.tmp.name) / "seats.json"
        self.cb = hm.core()
        self.saved = []
        patchers = [
            mock.patch.object(self.cb, "load_roster", return_value=[]),
            mock.patch.object(self.cb, "save_roster", side_effect=lambda rows: self.saved.append(rows)),
            mock.patch.object(self.cb, "load_catalog", return_value={
                "schema": 1, "defaults": {}, "lanes": {},
                "harness": [{"id": "claude", "kind": "claude"}, {"id": "grok", "kind": "grok"}],
                "places": {"proj": {"cwd": "/x", "allow_harness": ["claude"]}},
            }),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        # real harness_by_id/place_for read the stubbed catalog
        self.err = io.StringIO()

    def _import(self, data):
        if isinstance(data, str):
            self.seats.write_text(data)
        else:
            self.seats.write_text(json.dumps(data))
        with contextlib.redirect_stderr(self.err):
            return hm.import_seats(self.seats)

    def test_malformed_json_reports_instead_of_raising(self):
        self.assertEqual(self._import("{bad"), 0)
        self.assertIn("cannot parse seats file", self.err.getvalue())
        self.assertEqual(self.saved, [])

    def test_a_seat_missing_name_is_reported_not_a_keyerror(self):
        self.assertEqual(self._import([{"kind": "claude", "cwd": "/x"}]), 0)
        self.assertIn("no usable name", self.err.getvalue())
        self.assertEqual(self.saved, [])

    def test_unknown_kind_is_skipped(self):
        self.assertEqual(self._import([{"name": "s1", "kind": "nosuch", "cwd": "/x"}]), 0)
        self.assertIn("unknown harness", self.err.getvalue())
        self.assertEqual(self.saved, [])

    def test_place_allow_list_filters_the_seat(self):
        self.assertEqual(self._import([{"name": "s1", "kind": "grok", "cwd": "/x/proj"}]), 0)
        self.assertIn("does not allow", self.err.getvalue())
        self.assertEqual(self.saved, [])

    def test_a_valid_seat_joins_the_roster_once(self):
        self.assertEqual(self._import({"seats": [{"name": "s1", "kind": "claude", "cwd": "/x/proj"}]}), 1)
        self.assertEqual(len(self.saved), 1)
        row = self.saved[0][0]
        self.assertEqual((row["name"], row["kind"], row["cwd"], row["source"]),
                         ("s1", "claude", "/x/proj", "herdr-seats"))


if __name__ == "__main__":
    unittest.main()
