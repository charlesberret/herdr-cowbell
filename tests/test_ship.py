"""Ship notes: changelog heading and the CONTRIBUTING.md a stranger follows."""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ShipNotes(unittest.TestCase):
    def test_first_dated_changelog_heading_is_0_3_4(self):
        lines = (ROOT / "CHANGELOG.md").read_text().splitlines()
        dated = [ln for ln in lines if ln.startswith("## ") and "Unreleased" not in ln]
        self.assertTrue(dated, "changelog has no dated heading")
        self.assertEqual(dated[0], "## 0.3.4 — 2026-11-21")

    def test_no_bullet_is_listed_under_two_headings(self):
        # A release moves its bullets out of Unreleased; none may be left behind
        # or repeated under an older heading.
        sections, current = {}, None
        for line in (ROOT / "CHANGELOG.md").read_text().splitlines():
            if line.startswith("## "):
                current = line
                sections[current] = []
            elif current and line.startswith("- "):
                sections[current].append(line)
        self.assertTrue(sections.get("## 0.3.4 — 2026-11-21"), "0.3.4 section has no bullets")
        seen, repeated = set(), []
        for bullets in sections.values():
            repeated += [b for b in bullets if b in seen]
            seen.update(bullets)
        self.assertEqual(repeated, [])

    def test_contributing_names_the_suite_and_the_vendor_rule(self):
        text = (ROOT / "CONTRIBUTING.md").read_text()
        self.assertIn("python3 -m unittest discover -s tests -v", text)
        self.assertIn("scripts/vendor-core", text)
        self.assertIn("at least `0.3.4`", text)
        self.assertIn("Do not hand-edit `vendor/`.", text)

    def test_doctor_note_does_not_call_a_failed_read_an_empty_herd(self):
        for name in ("CHANGELOG.md", "CONTRIBUTING.md"):
            text = (ROOT / name).read_text()
            self.assertIn("A snapshot that cannot be read fails that line.", text, name)
            self.assertIn("It is not treated as an empty herd.", text, name)
            self.assertIn(
                "A snapshot value that is not an object fails the identity line and does not raise.",
                text,
                name,
            )
            self.assertIn("A missing snapshot key is still an empty herd.", text, name)

    def test_readme_development_points_at_contributing(self):
        text = (ROOT / "README.md").read_text()
        dev = text.split("## Development", 1)[1].split("## ", 1)[0]
        line = (
            "See [CONTRIBUTING.md](CONTRIBUTING.md) for the version pin, the doctor contract, "
            "and where a change goes."
        )
        self.assertIn(line, dev)
        trouble = text.split("## Troubleshooting", 1)[1].split("## ", 1)[0]
        self.assertNotIn("CONTRIBUTING.md", trouble)
        for banned in ("LA" "B-", "/" "Users/", "avicen" "na", "fici" "no", "hesi" "od"):
            self.assertNotIn(banned, line)

    def test_ship_notes_name_no_house_path_issue_id_or_machine(self):
        for name in ("CHANGELOG.md", "CONTRIBUTING.md"):
            text = (ROOT / name).read_text()
            for banned in ("LA" "B-", "/" "Users/", "avicen" "na", "fici" "no", "hesi" "od"):
                self.assertNotIn(banned, text, name)


class HouseClean(unittest.TestCase):
    """No tracked file names a house tracker id, a personal path, or a house machine."""

    SKIP_PARTS = {".git"}
    # The scanner has to spell out what it looks for, and its fixture has to trip it.
    SKIP_FILES = {
        "LICENSE",
        "scripts/public-surface-scan.sh",
        "tests/fixtures/public-surface/dirty/leak.txt",
    }
    BANNED = {
        "tracker id": re.compile(r"\b(?:" + "|".join(("LA" "B", "SY" "S", "OF" "C", "DS" "K")) + r")-[0-9]+"),
        "personal path": re.compile(re.escape("/" "Users/")),
        "house venv": re.compile(re.escape("." "venvs")),
        "machine name": re.compile(
            r"\b(?:"
            + "|".join(("avicen" "na", "fici" "no", "hesi" "od", "e" "co", "poly" "tonic",
                        "encos" "mic", "anaxi" "mander", "relay" "tower"))
            + r")\b",
            re.IGNORECASE,
        ),
        "patron constant": re.compile(re.escape("CHAR" "LES_")),
    }

    def tracked_files(self):
        try:
            out = subprocess.run(
                ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
            ).stdout.decode()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("not a git checkout")
        for rel in filter(None, out.split("\0")):
            parts = Path(rel).parts
            if self.SKIP_PARTS.intersection(parts) or rel in self.SKIP_FILES:
                continue
            if (ROOT / rel).is_file():
                yield rel

    def test_tracked_files_name_no_house_identifier(self):
        hits = []
        for rel in self.tracked_files():
            text = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
            banned = dict(self.BANNED)
            for name, pattern in banned.items():
                for n, line in enumerate(text.splitlines(), 1):
                    if pattern.search(line):
                        hits.append(f"{rel}:{n}: {name}")
        self.assertEqual(hits, [])
