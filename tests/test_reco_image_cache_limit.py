"""识别图缓存字节上限配置单元测试。"""

from __future__ import annotations

import unittest
from unittest.mock import call, patch

from maa.tasker import Tasker
from qfluentwidgets import RangeValidator

from app.common.config import cfg
from app.core.runner.maafw import apply_reco_image_cache_limit


class RecoImageCacheLimitTests(unittest.TestCase):
    def test_config_item_defaults_and_range(self):
        item = cfg.reco_image_cache_limit_mb
        self.assertEqual("Task", item.group)
        self.assertEqual("reco_image_cache_limit_mb", item.name)
        self.assertEqual(0, item.defaultValue)
        assert isinstance(item.validator, RangeValidator)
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

    def test_zero_limit_clears_previous_limit(self):
        with (
            patch.object(
                Tasker, "set_reco_image_cache_bytes", return_value=True
            ) as setter,
        ):
            result = apply_reco_image_cache_limit(0)

        self.assertTrue(result)
        setter.assert_called_once_with(0)

    def test_invalid_limit_is_ignored(self):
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

    def test_only_toolkit_initialization_is_once_per_process(self):
        from pathlib import Path

        from app.core.runner import maafw

        with (
            patch.object(maafw, "_initialized", False),
            patch.object(maafw, "_cache_limit_mb", 0),
            patch.object(maafw, "_save_draw", None),
            patch.object(maafw.Toolkit, "init_option") as init,
            patch.object(maafw.Tasker, "set_stdout_level"),
            patch.object(maafw.Tasker, "set_save_draw", return_value=True) as draw,
            patch.object(
                maafw, "apply_reco_image_cache_limit", return_value=True
            ) as limit,
        ):
            maafw.configure_process(Path("."), 512, True)
            maafw.configure_process(Path("."), 512, True)
            maafw.configure_process(Path("."), 128)
            maafw.configure_process(Path("."), 0)
        init.assert_called_once()
        self.assertEqual([call(512), call(128), call(0)], limit.call_args_list)
        self.assertEqual([call(True), call(False)], draw.call_args_list)
