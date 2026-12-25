"""WeChatOCR 配置入口单元测试。"""

from __future__ import annotations

import threading
import unittest
from unittest.mock import Mock, patch

from app.common.config import cfg
from app.core.runner.maafw import (
    MaaFW,
    apply_wechat_ocr_config,
    parse_wechat_ocr_config,
)


def _cfg_get(values):
    def get(item):
        for key, value in values.items():
            if item is key:
                return value
        return 0

    return get


class _Pending:
    def __init__(self, succeeded: bool):
        self.succeeded = succeeded

    def wait(self):
        return self


class _FakeResource:
    def __init__(self, configure_result: bool = True):
        self.calls: list[tuple] = []
        self.configure_result = configure_result
        self.post_result = True

    def use_auto_ep(self):
        self.calls.append(("use_auto_ep",))

    def configure_wechat_ocr(self, config: dict) -> bool:
        self.calls.append(("configure_wechat_ocr", config))
        return self.configure_result

    def post_bundle(self, path):
        self.calls.append(("post_bundle", path))
        return _Pending(self.post_result)

    def call_names(self) -> list[str]:
        return [call[0] for call in self.calls]


class WeChatOcrConfigItemTests(unittest.TestCase):
    def test_config_items_default_disabled_and_empty(self):
        self.assertFalse(cfg.wechat_ocr_enabled.defaultValue)
        self.assertEqual("Task", cfg.wechat_ocr_enabled.group)
        self.assertEqual("", cfg.wechat_ocr_config.defaultValue)
        self.assertEqual("Task", cfg.wechat_ocr_config.group)


class ParseWeChatOcrConfigTests(unittest.TestCase):
    def test_empty_or_dict_input(self):
        self.assertEqual({}, parse_wechat_ocr_config(""))
        self.assertEqual({}, parse_wechat_ocr_config("   "))
        self.assertEqual({}, parse_wechat_ocr_config(None))
        self.assertEqual({"a": 1}, parse_wechat_ocr_config({"a": 1}))

    def test_valid_json_object(self):
        self.assertEqual(
            {"model_dir": "C:/ocr"},
            parse_wechat_ocr_config('{"model_dir": "C:/ocr"}'),
        )

    def test_invalid_json_falls_back_to_empty_with_warning(self):
        with patch("app.core.runner.maafw.logger.warning") as warning:
            self.assertEqual({}, parse_wechat_ocr_config("{broken"))
        warning.assert_called_once()

    def test_non_object_json_falls_back_to_empty_with_warning(self):
        with patch("app.core.runner.maafw.logger.warning") as warning:
            self.assertEqual({}, parse_wechat_ocr_config("[1, 2]"))
        warning.assert_called_once()


class ApplyWeChatOcrConfigTests(unittest.TestCase):
    def test_disabled_does_not_call_resource(self):
        resource = _FakeResource()
        with patch.object(
            cfg, "get", side_effect=_cfg_get({cfg.wechat_ocr_enabled: False})
        ):
            result = apply_wechat_ocr_config(resource)

        self.assertIsNone(result)
        self.assertEqual([], resource.calls)

    def test_enabled_calls_configure_with_parsed_config(self):
        resource = _FakeResource()
        with patch.object(
            cfg,
            "get",
            side_effect=_cfg_get(
                {
                    cfg.wechat_ocr_enabled: True,
                    cfg.wechat_ocr_config: '{"model_dir": "C:/ocr"}',
                }
            ),
        ):
            result = apply_wechat_ocr_config(resource)

        self.assertTrue(result)
        self.assertEqual(
            [("configure_wechat_ocr", {"model_dir": "C:/ocr"})], resource.calls
        )

    def test_enabled_with_empty_config_uses_auto_discovery(self):
        resource = _FakeResource()
        with patch.object(
            cfg,
            "get",
            side_effect=_cfg_get(
                {cfg.wechat_ocr_enabled: True, cfg.wechat_ocr_config: ""}
            ),
        ):
            result = apply_wechat_ocr_config(resource)

        self.assertTrue(result)
        self.assertEqual([("configure_wechat_ocr", {})], resource.calls)

    def test_configure_false_logs_warning(self):
        resource = _FakeResource(configure_result=False)
        with (
            patch.object(
                cfg,
                "get",
                side_effect=_cfg_get(
                    {cfg.wechat_ocr_enabled: True, cfg.wechat_ocr_config: ""}
                ),
            ),
            patch("app.core.runner.maafw.logger.warning") as warning,
        ):
            result = apply_wechat_ocr_config(resource)

        self.assertFalse(result)
        warning.assert_called_once()

    def test_resource_without_api_logs_warning(self):
        with (
            patch.object(
                cfg, "get", side_effect=_cfg_get({cfg.wechat_ocr_enabled: True})
            ),
            patch("app.core.runner.maafw.logger.warning") as warning,
        ):
            result = apply_wechat_ocr_config(object())

        self.assertIsNone(result)
        warning.assert_called_once()


class LoadResourceWeChatOcrTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _make_runtime(resource: _FakeResource) -> MaaFW:
        runtime = MaaFW.__new__(MaaFW)
        runtime._lifecycle_lock = threading.RLock()
        runtime._cleanup_condition = threading.Condition()
        runtime._cleanup_in_progress = False
        runtime._init_resource = Mock(return_value=resource)
        return runtime

    async def test_enabled_configures_before_post_bundle(self):
        resource = _FakeResource()
        runtime = self._make_runtime(resource)
        with patch.object(
            cfg,
            "get",
            side_effect=_cfg_get(
                {
                    cfg.wechat_ocr_enabled: True,
                    cfg.wechat_ocr_config: '{"model_dir": "C:/ocr"}',
                }
            ),
        ):
            ok = await runtime.load_resource("C:/bundle")

        self.assertTrue(ok)
        self.assertEqual(
            ["use_auto_ep", "configure_wechat_ocr", "post_bundle"],
            resource.call_names(),
        )
        self.assertEqual(
            ("configure_wechat_ocr", {"model_dir": "C:/ocr"}), resource.calls[1]
        )
        self.assertEqual(("post_bundle", "C:/bundle"), resource.calls[2])

    async def test_disabled_skips_configure(self):
        resource = _FakeResource()
        runtime = self._make_runtime(resource)
        with patch.object(
            cfg, "get", side_effect=_cfg_get({cfg.wechat_ocr_enabled: False})
        ):
            ok = await runtime.load_resource("C:/bundle")

        self.assertTrue(ok)
        self.assertNotIn("configure_wechat_ocr", resource.call_names())
        self.assertEqual(["use_auto_ep", "post_bundle"], resource.call_names())

    async def test_configure_failure_still_loads_resource(self):
        resource = _FakeResource(configure_result=False)
        runtime = self._make_runtime(resource)
        with (
            patch.object(
                cfg, "get", side_effect=_cfg_get({cfg.wechat_ocr_enabled: True})
            ),
            patch("app.core.runner.maafw.logger.warning") as warning,
        ):
            ok = await runtime.load_resource("C:/bundle")

        self.assertTrue(ok)
        self.assertIn("post_bundle", resource.call_names())
        self.assertTrue(warning.called)

    async def test_invalid_json_config_passes_empty_dict(self):
        resource = _FakeResource()
        runtime = self._make_runtime(resource)
        with (
            patch.object(
                cfg,
                "get",
                side_effect=_cfg_get(
                    {
                        cfg.wechat_ocr_enabled: True,
                        cfg.wechat_ocr_config: "{broken",
                    }
                ),
            ),
            patch("app.core.runner.maafw.logger.warning") as warning,
        ):
            ok = await runtime.load_resource("C:/bundle")

        self.assertTrue(ok)
        self.assertEqual(
            ("configure_wechat_ocr", {}),
            resource.calls[1],
        )
        self.assertTrue(warning.called)


if __name__ == "__main__":
    unittest.main()
