"""Plan step A6: source text is checked out with LF on every platform (.gitattributes), so the pinned Atlas blob
hashes and the tests that read source text give the same answer on the Windows laptop as on Linux."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT = {".py", ".js", ".mjs", ".css", ".html", ".json", ".sql", ".md", ".csv", ".txt", ".yml"}
FOLDERS = ("src", "tests", "config", "scripts", "docs", ".github")


class LineEndings(unittest.TestCase):
    def test_attributes_pin_lf_and_keep_crlf_for_command_files(self):
        rules = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
        self.assertIn("* text=auto eol=lf", rules)
        self.assertIn("*.cmd text eol=crlf", rules)
        self.assertIn("src/market_pulse/intelligence/atlas_pinned/** -text", rules)

    def test_source_text_has_no_crlf(self):
        bad = []
        for folder in FOLDERS:
            base = ROOT / folder
            if not base.exists():
                continue
            for path in base.rglob("*"):
                if path.suffix in TEXT and path.is_file() and "__pycache__" not in path.parts \
                        and b"\r\n" in path.read_bytes():
                    bad.append(str(path.relative_to(ROOT)))
        self.assertEqual(bad, [], "checked out with CRLF: this checkout predates .gitattributes; save any local edits, then check the files out again")


if __name__ == "__main__":
    unittest.main()
