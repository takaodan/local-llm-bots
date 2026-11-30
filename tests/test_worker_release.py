import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from scripts.worker_release import copy_local_release


class LocalReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.package = self.repo / "local_llm_bots"
        (self.package / "worker").mkdir(parents=True)
        (self.package / "worker" / "runner.py").write_text("# uncommitted code\n")
        self.destination = self.root / "release"
        self.destination.mkdir()

    def test_copies_working_files_without_git_and_excludes_secrets_and_cache(self):
        (self.package / ".env").write_text("secret")
        (self.package / "__pycache__").mkdir()
        (self.package / "__pycache__" / "cached.py").write_text("cache")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "test.py").write_text("test")
        copy_local_release(self.repo, self.destination)
        copied = self.destination / "local_llm_bots" / "worker" / "runner.py"
        self.assertEqual(copied.read_text(), "# uncommitted code\n")
        self.assertFalse((copied.parents[1] / ".env").exists())
        self.assertFalse((copied.parents[1] / "__pycache__").exists())
        self.assertFalse((self.destination / "tests").exists())
        metadata = json.loads((self.destination / "release.json").read_text())
        self.assertEqual(metadata["sha256"]["local_llm_bots/worker/runner.py"],
                         hashlib.sha256(copied.read_bytes()).hexdigest())
        self.assertNotIn(str(self.repo), json.dumps(metadata))

    def test_snapshot_does_not_change_with_later_edits_or_overwrite(self):
        copy_local_release(self.repo, self.destination)
        source = self.package / "worker" / "runner.py"
        source.write_text("# later edit\n")
        with self.assertRaises(FileExistsError):
            copy_local_release(self.repo, self.destination)
        self.assertEqual((self.destination / "local_llm_bots" / "worker" / "runner.py")
                         .read_text(), "# uncommitted code\n")

    def test_rejects_links_before_copy(self):
        (self.package / "outside.py").symlink_to(self.root / "outside.py")
        with self.assertRaises(ValueError):
            copy_local_release(self.repo, self.destination)
        self.assertFalse((self.destination / "local_llm_bots").exists())

    def test_rejects_missing_package(self):
        with self.assertRaises(ValueError):
            copy_local_release(self.root / "missing", self.destination)
