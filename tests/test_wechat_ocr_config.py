"""WeChatOCR 配置入口单元测试。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from app.common.config import cfg
from app.core.runner.maafw import (
    MaaFW,
    apply_wechat_ocr_config,
    parse_wechat_ocr_config,
)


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

    def add_sink(self, sink):
        return 1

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
        self.assertIsNone(apply_wechat_ocr_config(resource, None))
        self.assertEqual([], resource.calls)

    def test_enabled_with_empty_config_uses_auto_discovery(self):
        resource = _FakeResource()
        self.assertTrue(apply_wechat_ocr_config(resource, ""))
        self.assertEqual([("configure_wechat_ocr", {})], resource.calls)

    def test_resource_without_api_logs_warning(self):
        with patch("app.core.runner.maafw.logger.warning") as warning:
            self.assertIsNone(apply_wechat_ocr_config(object(), {}))
        warning.assert_called_once()

    def test_configure_before_post_bundle(self):
        for raw, expected in [
            (None, None),
            ("", {}),
            ('{"model_dir":"C:/ocr"}', {"model_dir": "C:/ocr"}),
            ("{broken", {}),
        ]:
            with self.subTest(raw=raw):
                resource = _FakeResource()
                fw = MaaFW(wechat_ocr=raw)
                with patch("app.core.runner.maafw.Resource", return_value=resource):
                    self.assertTrue(fw.load_resource("C:/bundle"))
                calls: list[tuple] = [("use_auto_ep",)]
                if expected is not None:
                    calls.append(("configure_wechat_ocr", expected))
                self.assertEqual(calls + [("post_bundle", "C:/bundle")], resource.calls)

    def test_configure_failure_warns_and_still_loads_resource(self):
        resource = _FakeResource(configure_result=False)
        with (
            patch("app.core.runner.maafw.Resource", return_value=resource),
            patch("app.core.runner.maafw.logger.warning") as warning,
        ):
            self.assertTrue(MaaFW(wechat_ocr="").load_resource("C:/bundle"))
        warning.assert_called_once()
