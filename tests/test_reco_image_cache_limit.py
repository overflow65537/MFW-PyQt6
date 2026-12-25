"""识别图缓存字节上限配置单元测试。"""

from __future__ import annotations

import threading
import unittest
from unittest.mock import Mock, patch

from maa.tasker import Tasker

from app.common.config import cfg
from app.core.runner.maafw import MaaFW, apply_reco_image_cache_limit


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
            patch.object(cfg, "get", return_value=128),
            patch.object(
                Tasker, "set_reco_image_cache_bytes", return_value=True
            ) as setter,
        ):
            result = apply_reco_image_cache_limit()

        self.assertTrue(result)
        setter.assert_called_once_with(128 * 1024 * 1024)

    def test_zero_limit_does_not_call_native(self):
        with (
            patch.object(cfg, "get", return_value=0),
            patch.object(
                Tasker, "set_reco_image_cache_bytes", return_value=True
            ) as setter,
        ):
            result = apply_reco_image_cache_limit()

        self.assertIsNone(result)
        setter.assert_not_called()

    def test_invalid_limit_treated_as_unlimited(self):
        with (
            patch.object(cfg, "get", return_value="not-a-number"),
            patch.object(
                Tasker, "set_reco_image_cache_bytes", return_value=True
            ) as setter,
        ):
            result = apply_reco_image_cache_limit()

        self.assertIsNone(result)
        setter.assert_not_called()

    def test_native_failure_logs_warning(self):
        with (
            patch.object(cfg, "get", return_value=512),
            patch.object(Tasker, "set_reco_image_cache_bytes", return_value=False),
            patch("app.core.runner.maafw.logger.warning") as warning,
        ):
            result = apply_reco_image_cache_limit()

        self.assertFalse(result)
        warning.assert_called_once()

    def test_init_tasker_applies_limit_when_creating_tasker(self):
        runtime = MaaFW.__new__(MaaFW)
        runtime._lifecycle_lock = threading.RLock()
        runtime.tasker = None
        runtime.maa_context_sink = None
        runtime._embedded_context_sinks = []
        runtime._embedded_tasker_sinks = []
        runtime.maa_tasker_sink = None
        runtime.resource = object()
        runtime.controller = object()
        fake_tasker = Mock()

        with (
            patch("app.core.runner.maafw.Tasker", return_value=fake_tasker),
            patch("app.core.runner.maafw.apply_reco_image_cache_limit") as apply_limit,
        ):
            result = runtime._init_tasker()

        self.assertIs(fake_tasker, result)
        apply_limit.assert_called_once_with()
        fake_tasker.bind.assert_called_once_with(
            runtime.resource, runtime.controller
        )


if __name__ == "__main__":
    unittest.main()
