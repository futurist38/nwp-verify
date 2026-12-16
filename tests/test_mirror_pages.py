"""Tests for tools/mirror_pages.py."""
from __future__ import annotations

import base64
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import mirror_pages as mp  # noqa: E402


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        text=True,
        stderr=subprocess.DEVNULL,
    ).strip()


def _commit_orphan_snapshot(
    remote: Path,
    branch: str,
    files: dict[str, str],
    tmp_root: Path,
    name: str,
    message: str = "snapshot",
) -> str:
    work = tmp_root / f"seed_{name}"
    work.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        fp = work / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    idx = tmp_root / f"idx_{name}"
    env = dict(
        os.environ,
        GIT_INDEX_FILE=str(idx),
        GIT_AUTHOR_NAME="test",
        GIT_AUTHOR_EMAIL="test@example.com",
        GIT_COMMITTER_NAME="test",
        GIT_COMMITTER_EMAIL="test@example.com",
    )
    subprocess.run(
        ["git", f"--git-dir={remote}", f"--work-tree={work}", "add", "-A"],
        env=env,
        check=True,
    )
    tree = subprocess.check_output(
        ["git", f"--git-dir={remote}", "write-tree"],
        env=env,
        text=True,
    ).strip()
    commit = subprocess.check_output(
        ["git", f"--git-dir={remote}", "commit-tree", tree, "-m", message],
        env=env,
        text=True,
    ).strip()
    subprocess.run(
        ["git", f"--git-dir={remote}", "update-ref", f"refs/heads/{branch}", commit],
        check=True,
    )
    return commit


class MirrorPagesTest(unittest.TestCase):
    def _clean_env(self, overrides: dict[str, str] | None = None):
        keys = (
            "DRY_RUN",
            "PAGES_TARGET_URL",
            "PAGES_DEPLOY_KEY",
            "PAGES_DEPLOY_TOKEN",
            "PAGES_SOURCE_REMOTE",
            "PAGES_SOURCE_BRANCH",
            "PAGES_TARGET_REPO",
            "PAGES_TARGET_BRANCH",
        )
        saved = {k: os.environ.pop(k) for k in keys if k in os.environ}
        if overrides:
            os.environ.update(overrides)
        return saved

    def test_unconfigured_env_is_noop(self):
        saved = self._clean_env()
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mp.mirror_from_env()
            self.assertEqual(rc, 0)
            self.assertIn("미설정", buf.getvalue())
        finally:
            self._clean_env(saved)

    def test_dry_run_skips_mirroring(self):
        saved = self._clean_env({"DRY_RUN": "1", "PAGES_TARGET_URL": "/nonexistent/target.git"})
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = mp.mirror_from_env()
            self.assertEqual(rc, 0)
            self.assertIn("DRY_RUN", buf.getvalue())
        finally:
            self._clean_env(saved)

    def test_shallow_clone_mirrors_orphan_snapshot_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            origin = root / "origin.git"
            pages = root / "pages.git"
            subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
            subprocess.run(["git", "init", "--bare", "-q", str(pages)], check=True)

            # Seed main branch in origin so shallow clone works like actions/checkout@v4
            seed_main = root / "seed_main"
            seed_main.mkdir()
            _git(seed_main, "init", "-q", "-b", "main")
            _git(seed_main, "config", "user.name", "test")
            _git(seed_main, "config", "user.email", "test@example.com")
            (seed_main / "README.md").write_text("main\n", encoding="utf-8")
            _git(seed_main, "add", ".")
            _git(seed_main, "commit", "-q", "-m", "init main")
            _git(seed_main, "remote", "add", "origin", str(origin))
            _git(seed_main, "push", "-q", "origin", "main")

            # Seed orphan site-data in origin and older commit in pages
            _commit_orphan_snapshot(
                pages, "main", {"index.html": "old-standalone"}, root, "old_pages"
            )
            snap_files = {
                ".nojekyll": "",
                "app.js": "console.log('ok');",
                "index.html": "<title>에너지기상정보 플랫폼</title>",
                "energy_main/latest.json": '{"ok":true}',
                "manifest.json": '{"dates":["20261216"]}',
            }
            snap_sha = _commit_orphan_snapshot(
                origin, "site-data", snap_files, root, "site1"
            )

            # Clone shallowly via file:// (so --depth=1 actually creates a shallow clone)
            runner = root / "runner"
            subprocess.run(
                [
                    "git",
                    "clone",
                    "-q",
                    "--depth=1",
                    "--single-branch",
                    "--branch",
                    "main",
                    origin.as_uri(),
                    str(runner),
                ],
                check=True,
            )

            saved = self._clean_env({"PAGES_TARGET_URL": str(pages)})
            try:
                buf1 = io.StringIO()
                with redirect_stdout(buf1):
                    rc1 = mp.mirror_from_env(cwd=runner, sleep_fn=lambda _: None)
                self.assertEqual(rc1, 0)
                self.assertIn("미러링 완료", buf1.getvalue())

                dst_sha = subprocess.check_output(
                    ["git", "--git-dir", str(pages), "rev-parse", "refs/heads/main"],
                    text=True,
                ).strip()
                self.assertEqual(dst_sha, snap_sha)
                for rel, expected in snap_files.items():
                    actual = subprocess.check_output(
                        ["git", "--git-dir", str(pages), "show", f"refs/heads/main:{rel}"],
                        text=True,
                    )
                    self.assertEqual(actual, expected)

                # Idempotent second run
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc2 = mp.mirror_from_env(cwd=runner, sleep_fn=lambda _: None)
                self.assertEqual(rc2, 0)
                self.assertIn("이미 최신 상태", buf2.getvalue())
            finally:
                self._clean_env(saved)

    def test_race_recovery_converges_to_newest_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            origin = root / "origin.git"
            pages = root / "pages.git"
            subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
            subprocess.run(["git", "init", "--bare", "-q", str(pages)], check=True)

            runner = root / "runner"
            runner.mkdir()
            _git(runner, "init", "-q", "-b", "main")
            _git(runner, "remote", "add", "origin", str(origin))

            def full(label: str) -> dict[str, str]:
                return {
                    ".nojekyll": "",
                    "app.js": "console.log('ok');",
                    "manifest.json": "{}",
                    "index.html": label,
                }

            _commit_orphan_snapshot(pages, "main", full("v0"), root, "p0")
            sha1 = _commit_orphan_snapshot(origin, "site-data", full("v1"), root, "s1")

            orig_remote_branch_sha = mp._remote_branch_sha
            call_count = {"n": 0}
            newest = {"sha": sha1}

            def racing_remote_sha(target_url, dst_branch, **kw):
                sha = orig_remote_branch_sha(target_url, dst_branch, **kw)
                call_count["n"] += 1
                if call_count["n"] == 1:
                    # Simulate concurrent publishers advancing both pages and origin/site-data
                    _commit_orphan_snapshot(pages, "main", full("competing"), root, "p_race")
                    newest["sha"] = _commit_orphan_snapshot(
                        origin, "site-data", full("v2-newest"), root, "s2"
                    )
                return sha

            saved = self._clean_env({"PAGES_TARGET_URL": str(pages)})
            try:
                buf = io.StringIO()
                with mock.patch.object(mp, "_remote_branch_sha", side_effect=racing_remote_sha):
                    with redirect_stdout(buf):
                        rc = mp.mirror_from_env(cwd=runner, sleep_fn=lambda _: None)
                self.assertEqual(rc, 0)
                self.assertEqual(call_count["n"], 2)
                dst_sha = subprocess.check_output(
                    ["git", "--git-dir", str(pages), "rev-parse", "refs/heads/main"],
                    text=True,
                ).strip()
                self.assertEqual(dst_sha, newest["sha"])
                self.assertEqual(
                    subprocess.check_output(
                        ["git", "--git-dir", str(pages), "show", "refs/heads/main:index.html"],
                        text=True,
                    ),
                    "v2-newest",
                )
            finally:
                self._clean_env(saved)

    def test_refuses_incomplete_snapshot_missing_required_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            origin = root / "origin.git"
            pages = root / "pages.git"
            subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
            subprocess.run(["git", "init", "--bare", "-q", str(pages)], check=True)

            runner = root / "runner"
            runner.mkdir()
            _git(runner, "init", "-q", "-b", "main")
            _git(runner, "remote", "add", "origin", str(origin))

            expected_pages_sha = _commit_orphan_snapshot(
                pages, "main", {"index.html": "healthy-site"}, root, "healthy"
            )
            # Simulate the 3-file test fixture that lacks index.html, app.js, .nojekyll
            _commit_orphan_snapshot(
                origin,
                "site-data",
                {
                    "manifest.json": '{"keep":true}',
                    "archive/a.txt": "sample",
                    "vilage_d1/index.json": "{}",
                },
                root,
                "partial",
            )

            saved = self._clean_env({"PAGES_TARGET_URL": str(pages)})
            try:
                with self.assertRaisesRegex(RuntimeError, "안전 차단"):
                    mp.mirror_from_env(cwd=runner, sleep_fn=lambda _: None)
                actual_pages_sha = subprocess.check_output(
                    ["git", "--git-dir", str(pages), "rev-parse", "refs/heads/main"],
                    text=True,
                ).strip()
                self.assertEqual(actual_pages_sha, expected_pages_sha)
            finally:
                self._clean_env(saved)

    def test_refuses_local_origin_push_to_external_github(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            origin = root / "origin.git"
            subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
            runner = root / "runner"
            runner.mkdir()
            _git(runner, "init", "-q", "-b", "main")
            _git(runner, "remote", "add", "origin", str(origin))

            for env_vars in (
                {"PAGES_DEPLOY_KEY": "fake-private-key"},
                {"PAGES_DEPLOY_TOKEN": "fake-token"},
            ):
                saved = self._clean_env(env_vars)
                try:
                    with self.assertRaisesRegex(RuntimeError, "안전 차단"):
                        mp.mirror_from_env(cwd=runner, sleep_fn=lambda _: None)
                finally:
                    self._clean_env(saved)

    def test_redaction_and_ssh_key_normalization(self):
        token = "github_pat_secret_12345"
        basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
        raw_err = f"fatal: auth failed for token {token} with header basic {basic}"
        cleaned = mp.redact(raw_err, (token, basic))
        self.assertNotIn(token, cleaned)
        self.assertNotIn(basic, cleaned)
        self.assertEqual(cleaned.count("***"), 2)

        with tempfile.TemporaryDirectory() as tmp:
            key_path = mp.write_ssh_key("-----BEGIN OPENSSH PRIVATE KEY-----\r\nabc\r\n-----END OPENSSH PRIVATE KEY-----", Path(tmp))
            content = key_path.read_text(encoding="utf-8")
            self.assertTrue(content.endswith("\n"))
            self.assertNotIn("\r", content)
            self.assertEqual(stat.S_IMODE(key_path.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
