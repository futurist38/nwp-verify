from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import publish_staging


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
    ).stdout.strip()


class PublishStagingTest(unittest.TestCase):
    def test_local_snapshot_overlays_assets_and_preserves_operational_data(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            root = Path(tmp)
            origin = root / "origin.git"
            checkout = root / "checkout"
            origin.mkdir()
            checkout.mkdir()
            git(origin, "init", "-q", "--bare")
            git(checkout, "init", "-q", "-b", "staging")
            git(checkout, "config", "user.name", "Fixture")
            git(checkout, "config", "user.email", "fixture@example.test")
            git(checkout, "remote", "add", "origin", str(origin))
            production = {
                "index.html": "<html>production</html>", "app.js": "production script",
                ".nojekyll": "", "manifest.json": "production manifest",
                "energy_main/latest.json": "production bundle", "grids/latest.json": "production grids",
                "briefing/latest.json": "production briefing",
            }
            for name, body in production.items():
                path = checkout / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body, encoding="utf-8")
            git(checkout, "add", ".")
            git(checkout, "commit", "-qm", "site-data snapshot")
            git(origin, "fetch", "-q", str(checkout), "HEAD:refs/heads/site-data")

            stage = checkout / "site"
            stage.mkdir()
            stage_html = (
                '<head><meta content="noindex" name="robots"></head>'
                '<h1>에너지기상정보 플랫폼</h1><div id="freshPill"></div>'
            )
            (stage / "index.html").write_text(stage_html, encoding="utf-8")
            (stage / "app.js").write_text("staging script", encoding="utf-8")
            (stage / "manifest.json").write_text("staging manifest", encoding="utf-8")
            (stage / "energy_main").mkdir()
            (stage / "energy_main" / "latest.json").write_text("staging bundle", encoding="utf-8")

            output = root / "output"
            self.assertEqual(publish_staging.publish_from_env(checkout, out_dir=output), 0)
            html = (output / "index.html").read_text(encoding="utf-8")
            self.assertEqual(html.count(publish_staging.ROBOTS_TAG), 1)
            self.assertIn("TEST · 스테이징", html)
            self.assertEqual((stage / "index.html").read_text(encoding="utf-8"), stage_html)
            self.assertEqual((output / "app.js").read_text(encoding="utf-8"), "staging script")
            for name in ("manifest.json", "energy_main/latest.json", "grids/latest.json", "briefing/latest.json"):
                self.assertEqual((output / name).read_text(encoding="utf-8"), production[name])
            self.assertFalse((output / ".git").exists())
            self.assertEqual(git(checkout, "branch", "--show-current"), "staging")

    def test_columns_are_added_only_when_an_index_exists(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as output:
            root = Path(tmp)
            columns, snapshot = root / "column", root / "snapshot"
            (columns / "gfs_2026122200").mkdir(parents=True)
            snapshot.mkdir()
            self.assertFalse(publish_staging.add_columns(columns, snapshot))
            self.assertFalse((snapshot / "column").exists())
            self.assertIn("::warning::", output.getvalue())
            (columns / "gfs_2026122200" / "f003.u8.gz").write_bytes(b"x")
            (columns / ".gfs_2026122206.part").mkdir()
            (columns / "index.json").write_text("{}", encoding="utf-8")
            self.assertTrue(publish_staging.add_columns(columns, snapshot))
            self.assertEqual(sorted(p.name for p in (snapshot / "column").iterdir()), ["gfs_2026122200", "index.json"])

    def test_production_and_source_targets_are_blocked_before_secret_check(self):
        for target in (
            "kpx-energy-met/kpx-energy-met.github.io",
            "another-owner/KPX-ENERGY-MET-test",
            "futurist38/nwp-verify",
            "Futurist38/NWP-Verify",
        ):
            with self.subTest(target=target), patch.dict(os.environ, {"STAGING_TARGET_REPO": target}, clear=True):
                with self.assertRaisesRegex(RuntimeError, "운영·원본 레포 배포 차단"):
                    publish_staging.publish_from_env(Path("/nonexistent"))

        with patch.dict(os.environ, {"STAGING_TARGET_REPO": "custom/repo", "GITHUB_REPOSITORY": "custom/repo"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "운영·원본 레포 배포 차단"):
                publish_staging.publish_from_env(Path("/nonexistent"))

        with patch.dict(os.environ, {"STAGING_TARGET_BRANCH": "site-data"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "site-data 브랜치"):
                publish_staging.publish_from_env(Path("/nonexistent"))

    def test_missing_credentials_exits_successfully_without_git(self):
        with patch.dict(os.environ, {}, clear=True), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(publish_staging.publish_from_env(Path("/nonexistent")), 0)
        self.assertIn("::notice::", output.getvalue())


if __name__ == "__main__":
    unittest.main()
