"""识别图缓存字节上限配置单元测试。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from maa.tasker import Tasker

from app.common.config import cfg
from app.core.runner.maafw import apply_reco_image_cache_limit


class RecoImageCacheLimitTests(unittest.TestCase):
    def test_config_item_defaults_and_range(self):
        item = cfg.reco_image_cache_limit_mb
        self.assertEqual("Task", item.group)
        self.assertEqual("reco_image_cache_limit_mb", item.name)
        self.assertEqual(0, item.defaultValue)
        self.assertEqual(0, item.validator.min)
        self.assertEqual(4096, item.validator.max)

    def test_positive_limit_sets_bytes(self):
        with (
            patch.object(
                Tasker, "set_reco_image_cache_bytes", return_value=True
            ) as setter,
        ):
            result = apply_reco_image_cache_limit(128)

        self.assertTrue(result)
        setter.assert_called_once_with(128 * 1024 * 1024)

    def test_zero_limit_does_not_call_native(self):
        with (
            patch.object(
                Tasker, "set_reco_image_cache_bytes", return_value=True
            ) as setter,
        ):
            result = apply_reco_image_cache_limit(0)

        self.assertIsNone(result)
        setter.assert_not_called()

    def test_invalid_limit_treated_as_unlimited(self):
        with (
            patch.object(
                Tasker, "set_reco_image_cache_bytes", return_value=True
            ) as setter,
        ):
            result = apply_reco_image_cache_limit("not-a-number")

        self.assertIsNone(result)
        setter.assert_not_called()

    def test_native_failure_logs_warning(self):
        with (
            patch.object(Tasker, "set_reco_image_cache_bytes", return_value=False),
            patch("app.core.runner.maafw.logger.warning") as warning,
        ):
            result = apply_reco_image_cache_limit(512)

        self.assertFalse(result)
        warning.assert_called_once()


    def test_process_cache_is_configured_once(self):
        from pathlib import Path
        from app.core.runner import maafw
        with (
            patch.object(maafw, "_initialized", False),
            patch.object(maafw.Toolkit, "init_option"),
            patch.object(maafw.Tasker, "set_save_draw"),
            patch.object(maafw, "apply_reco_image_cache_limit") as limit,
        ):
            maafw.configure_process(Path("."), 512)
            maafw.configure_process(Path("."), 128)
        limit.assert_called_once_with(512)
