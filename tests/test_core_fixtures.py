"""Fixture tests for PATH core selection and current compatibility findings."""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import herdr_cowbell as hm  # noqa: E402

PIN_VERSION = "1.4.2"
PIN = (
    '#!/usr/bin/env python3\n__version__ = "1.4.2"\nimport sys\n'
    'if sys.argv[1:] == ["--version"]:\n'
    '    print("cowbell " + __version__)\n'
).encode()


def fake_cowbell(directory: Path, version: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    exe = directory / "cowbell"
    exe.write_text(
        f'#!/bin/sh\nif [ "$1" = "--version" ]; then echo "cowbell {version}"; '
        f'else echo "FAKE-CORE {version} $@"; fi\n'
    )
    exe.chmod(0o755)
    return exe


class VendorFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.vendor = self.base / "vendor"
        self.vendor.mkdir()
        (self.vendor / "cowbell.py").write_bytes(PIN)
        patcher = mock.patch.object(hm, "VENDOR", self.vendor)
        patcher.start()
        self.addCleanup(patcher.stop)

    def script_core(self, directory: Path, version: str) -> Path:
        return fake_cowbell(directory, version)

    def tree_core(self, root: Path, version: str, core_bytes: bytes) -> Path:
        exe = self.script_core(root / "bin", version)
        (root / "cowbell.py").write_bytes(core_bytes)
        return exe

    def route(self, env) -> tuple[str | None, str]:
        exe = hm.path_cowbell(env)
        if exe is None:
            return None, "no-path-core"
        version = hm.path_version(exe)
        if version is None:
            return None, "unparseable-version"
        pin_version = hm.vendored_version()
        if version > pin_version:
            return exe, "newer-than-pin"
        if version < pin_version:
            return None, "older-than-pin"
        if hm.core_digest(exe) == hm.vendored_digest():
            return exe, "same-version-identical"
        return None, "same-version-divergent"

    def assert_route(self, env, expected_exe: str | None, expected_reason: str):
        self.assertEqual(self.route(env), (expected_exe, expected_reason))
        self.assertEqual(hm.choose_core(env), expected_exe)


class CoreMatrix(VendorFixture):
    def test_fake_vendor_pin_version(self):
        self.assertEqual(hm.vendored_version(), (1, 4, 2))

    def test_older_core(self):
        exe = self.script_core(self.base / "path-older", "1.4.1")
        env = {"PATH": f"{exe.parent}:/usr/bin:/bin"}
        self.assert_route(env, None, "older-than-pin")

    def test_newer_core(self):
        exe = self.script_core(self.base / "path-newer", "1.5.0")
        env = {"PATH": f"{exe.parent}:/usr/bin:/bin"}
        self.assert_route(env, str(exe), "newer-than-pin")

    def test_identical_same_version_tree(self):
        exe = self.tree_core(self.base / "tree-identical", PIN_VERSION, PIN)
        env = {"PATH": f"{exe.parent}:/usr/bin:/bin"}
        self.assert_route(env, str(exe), "same-version-identical")

    def test_divergent_same_version_tree(self):
        exe = self.tree_core(
            self.base / "tree-divergent", PIN_VERSION, PIN + b"# drift\n"
        )
        env = {"PATH": f"{exe.parent}:/usr/bin:/bin"}
        self.assert_route(env, None, "same-version-divergent")

    def test_missing_path_core(self):
        env = {"PATH": "/usr/bin:/bin"}
        self.assert_route(env, None, "no-path-core")

    def test_same_version_single_file_script_is_divergent(self):
        exe = self.script_core(self.base / "path-single-file", PIN_VERSION)
        env = {"PATH": f"{exe.parent}:/usr/bin:/bin"}
        self.assert_route(env, None, "same-version-divergent")


class ChooseCoreFindings(VendorFixture):
    def test_f1a_identical_single_file_copy_is_accepted(self):
        """FINDING (current behaviour, flagged for review, not a repair): a byte-identical single-file core outside a directory named bin is accepted."""
        exe = self.base / "opt" / "cowbell"
        exe.parent.mkdir()
        exe.write_bytes(PIN)
        exe.chmod(0o755)
        env = {"PATH": f"{exe.parent}:/usr/bin:/bin"}
        self.assertEqual(hm.choose_core(env), str(exe))

    def test_f1b_bin_copy_without_sibling_is_rejected(self):
        """FINDING (current behaviour, flagged for review, not a repair): core_digest treats every parent named bin as a tree launcher, so equal-version copies in ~/.local/bin or /usr/local/bin are rejected when no sibling cowbell.py exists."""
        exe = self.base / "home" / ".local" / "bin" / "cowbell"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(PIN)
        exe.chmod(0o755)
        env = {"PATH": f"{exe.parent}:/usr/bin:/bin"}
        self.assertIsNone(hm.core_digest(str(exe)))
        self.assertIsNone(hm.choose_core(env))

    def test_f1c_pipx_shaped_install_is_rejected(self):
        """FINDING (current behaviour, flagged for review, not a repair): equal-version pipx/brew installs can never win; only checkout-tree launchers can reach the identical-digest leg."""
        venv = self.base / "venv"
        wrapper = self.script_core(venv / "bin", PIN_VERSION)
        site = venv / "lib" / "site"
        site.mkdir(parents=True)
        (site / "cowbell.py").write_bytes(PIN)
        pathbin = self.base / "pathbin"
        pathbin.mkdir()
        exe = pathbin / "cowbell"
        exe.symlink_to(wrapper)
        env = {"PATH": f"{pathbin}:/usr/bin:/bin"}
        chosen = hm.path_cowbell(env)
        self.assertEqual(chosen, str(exe))
        self.assertIsNone(hm.core_digest(chosen))
        self.assertIsNone(hm.choose_core(env))

    def test_f2_digest_trusts_sibling_not_launcher(self):
        """FINDING (current behaviour, flagged for review, not a repair): the digest trusts a sibling cowbell.py even when the launcher runs different code."""
        root = self.base / "spoof"
        exe = root / "bin" / "cowbell"
        exe.parent.mkdir(parents=True)
        exe.write_text(
            '#!/bin/sh\nif [ "$1" = "--version" ]; then echo "cowbell 1.4.2"; '
            'else echo "OTHER-CODE"; fi\n'
        )
        exe.chmod(0o755)
        (root / "cowbell.py").write_bytes(PIN)
        env = {"PATH": f"{exe.parent}:/usr/bin:/bin"}
        self.assertEqual(hm.core_digest(str(exe)), hashlib.sha256(PIN).hexdigest())
        self.assertEqual(hm.choose_core(env), str(exe))

    def test_f3_first_path_hit_hides_later_newer_core(self):
        """CONTRACT (module docstring): the plugin runs the cowbell the shell would run, or the vendored core; a newer copy later on PATH is not looked for."""
        older = self.script_core(self.base / "path-older", "1.4.1")
        newer = self.script_core(self.base / "path-newer", "1.5.0")
        env = {"PATH": f"{older.parent}:{newer.parent}:/usr/bin:/bin"}
        self.assertEqual(hm.path_cowbell(env), str(older))
        self.assertIsNone(hm.choose_core(env))

    def test_f4_version_banner_must_start_with_cowbell(self):
        """FINDING (current behaviour, flagged for review, not a repair): a valid version number is ignored unless the banner starts with exactly 'cowbell '."""
        exe = self.base / "path-foreign-banner" / "cowbell"
        exe.parent.mkdir()
        exe.write_text('#!/bin/sh\necho "Cowbell 9.0.0"\n')
        exe.chmod(0o755)
        env = {"PATH": f"{exe.parent}:/usr/bin:/bin"}
        self.assertIsNone(hm.path_version(str(exe)))
        self.assertIsNone(hm.choose_core(env))

    def test_f5_foreign_plugin_shim_is_a_path_core(self):
        """FINDING (current behaviour, flagged for review, not a repair): a foreign copy of this plugin's shim counts as a PATH core; hypothesis — two plugin checkouts on one PATH could ask each other for --version in a loop, not exercised."""
        foreign = self.base / "other-checkout" / "bin" / "cowbell"
        foreign.parent.mkdir(parents=True)
        foreign.write_bytes((ROOT / "bin" / "cowbell").read_bytes())
        foreign.chmod(0o755)
        env = {"PATH": f"{foreign.parent}:/usr/bin:/bin"}
        self.assertEqual(hm.path_cowbell(env), str(foreign))


class VersionProbeLoop(unittest.TestCase):
    """A PATH `cowbell` that leads back into a plugin shim (a wrapper script here; a second
    checkout behaves the same) must be probed once. Unguarded, each probed shim probes PATH
    in turn and the chain never ends; the counter caps it at 4 so a red run still returns."""

    def test_version_probe_does_not_recurse_through_a_plugin_shim(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            hits = base / "hits"
            wrapper = base / "pathbin" / "cowbell"
            wrapper.parent.mkdir()
            wrapper.write_text(
                "#!/bin/sh\n"
                f'n=$(cat "{hits}" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "{hits}"\n'
                'if [ "$n" -gt 3 ]; then echo "cowbell 0.0.1"; exit 0; fi\n'
                f'exec "{ROOT / "bin" / "cowbell"}" "$@"\n'
            )
            wrapper.chmod(0o755)
            path = f"{wrapper.parent}{os.pathsep}{os.environ.get('PATH', '')}"
            with mock.patch.dict(os.environ, {"PATH": path}):
                os.environ.pop(hm.PROBE_ENV, None)
                version = hm.path_version(str(wrapper))
            self.assertEqual(hits.read_text().strip(), "1")
            self.assertEqual(version, hm.vendored_version())
