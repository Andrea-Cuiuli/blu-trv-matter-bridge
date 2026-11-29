# SPDX-License-Identifier: Apache-2.0
"""Check the release and contribution policies against disposable Git history."""

import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"


class ReleasePolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "user.name", "Fixture Author")
        self.git("config", "commit.gpgSign", "false")
        self.git("config", "tag.gpgSign", "false")
        self.git("commit", "--allow-empty", "-qm", "Historical subject")
        self.base = self.git("rev-parse", "HEAD")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def check(self, event):
        return subprocess.run(
            ["python3", TOOLS / "check_commits.py"],
            cwd=self.repo,
            check=False,
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "BASE_SHA": self.base,
                "HEAD_SHA": self.git("rev-parse", "HEAD"),
                "GITHUB_EVENT_NAME": event,
            },
        )

    def test_new_subjects_and_author_trailers(self):
        self.git(
            "commit", "--allow-empty", "-qsm", "feat(matter)!: change endpoint identity"
        )
        self.assertEqual(self.check("push").returncode, 0)
        self.git("commit", "--allow-empty", "-qsm", "fixed it")
        self.git(
            "commit",
            "--allow-empty",
            "-qm",
            "fix: repair link",
            "-m",
            "Signed-off-by: Different Author <other@example.invalid>",
        )
        for event in ("push", "pull_request"):
            result = self.check(event)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("expected a Conventional Commit", result.stderr)
            self.assertIn("missing Signed-off-by", result.stderr)

    def test_generated_merge_and_signed_off_pr_history(self):
        self.git("switch", "-qc", "topic")
        self.git("commit", "--allow-empty", "-qsm", "docs: explain source releases")
        self.git("switch", "-q", "main")
        self.git("merge", "--no-ff", "-qm", "Merge pull request", "topic")
        self.assertEqual(self.check("push").returncode, 0)
        self.assertIn("missing Signed-off-by", self.check("pull_request").stderr)

    def test_checksums_describe_tag_contents(self):
        name = "custom_components/blu_trv_bridge/manifest.json"
        manifest = self.repo / name
        manifest.parent.mkdir(parents=True)
        payload = b'{"version": "0.2.1"}\n'
        manifest.write_bytes(payload)
        self.git("add", name)
        self.git("commit", "-qsm", "chore(release): prepare v0.2.1")
        self.git("tag", "-a", "v0.2.1", "-m", "Version 0.2.1")
        self.git("tag", "v0.2.2")
        manifest.write_text('{"version": "0.2.2"}')
        (self.repo / "untracked.txt").touch()
        command = ["bash", TOOLS / "source_checksums.sh"]
        listing = subprocess.check_output(
            [*command, "v0.2.1"], cwd=self.repo, text=True
        )
        self.assertEqual(listing, f"{hashlib.sha256(payload).hexdigest()}  ./{name}\n")
        wrong = subprocess.run(
            [*command, "v0.2.2"],
            cwd=self.repo,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn("differs from manager manifest version", wrong.stderr)
