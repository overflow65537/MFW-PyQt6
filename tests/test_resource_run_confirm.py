"""首次资源运行确认：身份指纹与确认流程。"""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from app.core.config.settings import save_preferences, CoreSettings

from app.core.utils.resource_run_confirm import (
    acknowledge_resource_run,
    build_resource_run_identity,
    is_resource_run_acknowledged,
    parse_github_owner_repo,
    resource_run_fingerprint,
)


class ResourceRunIdentityTest(unittest.TestCase):
    def test_prefers_translated_label(self) -> None:
        identity = build_resource_run_identity(
            {
                "name": "raw",
                "label": "展示名",
                "github": "https://github.com/owner/repo",
                "contact": "me@example.com",
            }
        )
        self.assertEqual(identity["name"], "展示名")
        self.assertEqual(identity["github"], "https://github.com/owner/repo")
        self.assertEqual(identity["github_owner"], "owner")
        self.assertEqual(identity["github_repo"], "repo")
        self.assertEqual(identity["contact"], "me@example.com")

    def test_github_falls_back_to_url(self) -> None:
        identity = build_resource_run_identity(
            {"name": "Demo", "url": "https://github.com/a/b"}
        )
        self.assertEqual(identity["github"], "https://github.com/a/b")
        self.assertEqual(identity["github_owner"], "a")
        self.assertEqual(identity["github_repo"], "b")

    def test_non_github_host_is_not_parsed_as_owner_repo(self) -> None:
        identity = build_resource_run_identity(
            {"name": "Demo", "github": "https://evil.example/overflow65537/MAA_Punish"}
        )
        self.assertEqual(
            identity["github"], "https://evil.example/overflow65537/MAA_Punish"
        )
        self.assertEqual(identity["github_owner"], "")
        self.assertEqual(identity["github_repo"], "")

    def test_fingerprint_changes_with_github(self) -> None:
        left = resource_run_fingerprint(
            {"name": "Demo", "github": "https://a", "contact": ""}
        )
        right = resource_run_fingerprint(
            {"name": "Demo", "github": "https://b", "contact": ""}
        )
        self.assertNotEqual(left, right)

    def test_parse_https_and_ssh_repo(self) -> None:
        self.assertEqual(
            parse_github_owner_repo("https://github.com/overflow65537/MAA_Punish"),
            ("overflow65537", "MAA_Punish"),
        )
        self.assertEqual(
            parse_github_owner_repo("https://github.com/owner/repo.git"),
            ("owner", "repo"),
        )
        self.assertEqual(
            parse_github_owner_repo("git@github.com:owner/repo.git"),
            ("owner", "repo"),
        )
        self.assertIsNone(parse_github_owner_repo("https://example.com/owner/repo"))
        self.assertIsNone(parse_github_owner_repo(""))


class ResourceRunAcknowledgeTest(unittest.TestCase):
    def test_acknowledge_then_skip(self) -> None:
        identity = {"name": "Demo", "github": "https://github.com/a/b", "contact": "hi"}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertFalse(is_resource_run_acknowledged(identity, root))
            self.assertFalse((root / "config").exists())
            acknowledge_resource_run(identity, root)
            self.assertTrue(is_resource_run_acknowledged(identity, root))
            other = {**identity, "github": "https://github.com/evil/repo"}
            self.assertFalse(is_resource_run_acknowledged(other, root))

    def test_concurrent_confirmation_and_old_editor_snapshot(self):
        from concurrent.futures import ThreadPoolExecutor

        with TemporaryDirectory() as directory:
            root = Path(directory)
            preferences = {
                "Privacy": {"telemetry_enabled": False},
                "Security": {"acknowledged_resource_runs": "[]"},
            }
            with ThreadPoolExecutor(4) as pool:
                list(
                    pool.map(
                        lambda i: acknowledge_resource_run({"name": str(i)}, root),
                        range(10),
                    )
                )
            save_preferences(root / "config/config.json", preferences)
            for i in range(10):
                self.assertTrue(is_resource_run_acknowledged({"name": str(i)}, root))
            self.assertFalse(CoreSettings.read(root).telemetry)
