"""/api/build names the commit the running code came from (14 Dec 2026). The build id hashes the files on disk and
differs between Windows (CRLF) and Linux (LF) checkouts of the same commit; the commit does not."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest import TestCase, skipUnless

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from market_pulse import perf

GIT = shutil.which("git")


@skipUnless(GIT, "needs the git program")
class GitIdentity(TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "src").mkdir()
        (self.root / "config").mkdir()
        (self.root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        (self.root / "config" / "b.json").write_text("{}\n", encoding="utf-8")
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "one")

    def git(self, *args):
        # An identity for commits and annotated tags: a CI runner has none configured.
        return subprocess.run([GIT, "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def test_a_clean_checkout(self):
        found = perf.git_identity(self.root)
        self.assertEqual(found, {"commit": self.git("rev-parse", "HEAD"), "branch": "main", "modified": False,
                                 "release": None})

    def test_an_edited_tracked_file_is_reported(self):
        (self.root / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
        self.assertTrue(perf.git_identity(self.root)["modified"])

    def test_a_new_untracked_file_or_one_outside_src_and_config_is_not(self):
        (self.root / "src" / "new.py").write_text("y = 1\n", encoding="utf-8")
        (self.root / "notes.txt").write_text("n\n", encoding="utf-8")
        self.assertFalse(perf.git_identity(self.root)["modified"])

    def test_a_release_tag(self):
        self.git("tag", "-a", "release-2026-12-14", "-m", "r")
        self.assertEqual(perf.git_identity(self.root)["release"], "release-2026-12-14")

    def test_packed_refs_and_a_detached_head(self):
        commit = self.git("rev-parse", "HEAD")
        self.git("pack-refs", "--all")
        self.assertEqual(perf.git_identity(self.root)["commit"], commit)
        self.git("checkout", "-q", "--detach")
        found = perf.git_identity(self.root)
        self.assertEqual((found["commit"], found["branch"]), (commit, None))

    def test_without_the_git_program_the_folder_still_names_the_commit(self):
        commit = self.git("rev-parse", "HEAD")
        real = perf._git_binary
        perf._git_binary = lambda: None
        try:
            self.assertEqual(perf.git_identity(self.root),
                             {"commit": commit, "branch": "main", "modified": None, "release": None})
        finally:
            perf._git_binary = real


class NoRepository(TestCase):
    def test_a_folder_that_is_not_a_repository(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(perf.git_identity(Path(folder)),
                             {"commit": None, "branch": None, "modified": None, "release": None})

    def test_the_running_identity_carries_the_fields(self):
        for key in ("build", "commit", "branch", "modified", "release"):
            self.assertIn(key, perf.IDENTITY)
