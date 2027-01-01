"""MaaFW 事件 sink 适配单元测试（MaaFw 6.0 语义）。"""

from __future__ import annotations

import unittest
from unittest.mock import Mock

from maa.context import Context, ContextEventSink
from maa.event_sink import NotificationType
from maa.resource import Resource, ResourceEventSink

from app.core.runner.maafw import (
    MaaContextSink,
    MaaResourceEventSink,
    TaskRunResult,
)


class TaskRunResultTests(unittest.TestCase):
    def test_bool_semantics_only_succeeded_is_truthy(self):
        self.assertTrue(TaskRunResult.SUCCEEDED)
        self.assertFalse(TaskRunResult.FAILED)
        self.assertFalse(TaskRunResult.CANCELLED)

    def test_value_matches_string(self):
        self.assertEqual("succeeded", TaskRunResult.SUCCEEDED)
        self.assertEqual("failed", TaskRunResult.FAILED)
        self.assertEqual("cancelled", TaskRunResult.CANCELLED)


class MaaContextSinkRecognitionRoiTests(unittest.TestCase):
    def setUp(self):
        self.payloads: list[dict] = []
        self.detail = ContextEventSink.NodeRecognitionDetail(
            task_id=1, reco_id=1, name="NodeA", focus=None
        )
        self.context = Mock(spec=Context)
        self.sink = MaaContextSink(self.payloads.append)

    def test_cancelled_recognition_clears_roi(self):
        self.sink.roi_enabled = True
        self.sink.on_node_recognition(
            self.context, NotificationType.Cancelled, self.detail
        )

        self.assertEqual(
            [{"name": "recognition_roi", "clear": True, "node": "NodeA"}],
            self.payloads,
        )

    def test_failed_recognition_still_clears_roi(self):
        self.sink.roi_enabled = True
        self.sink.on_node_recognition(self.context, NotificationType.Failed, self.detail)

        self.assertEqual(
            [{"name": "recognition_roi", "clear": True, "node": "NodeA"}],
            self.payloads,
        )

    def test_cancelled_recognition_skipped_when_roi_monitor_disabled(self):
        self.sink.roi_enabled = False
        self.sink.on_node_recognition(
            self.context, NotificationType.Cancelled, self.detail
        )

        self.assertEqual([], self.payloads)


class MaaResourceSinkPayloadTests(unittest.TestCase):
    def test_failed_loading_payload_carries_diagnostics(self):
        payloads: list[dict] = []
        sink = MaaResourceEventSink(payloads.append)
        errors = [
            {"code": "path_not_found", "file": "pipeline/a.json"},
            {"code": "duplicate_node", "node": "ClickStart", "field": "recognition"},
        ]
        detail = ResourceEventSink.ResourceLoadingDetail(
            res_id=3, path="C:/bundle/pipeline", type="bundle", hash="", errors=errors
        )

        sink.on_resource_loading(Mock(spec=Resource), NotificationType.Failed, detail)

        self.assertEqual(
            [
                {
                    "name": "resource",
                    "status": 3,
                    "res_id": 3,
                    "path": "C:/bundle/pipeline",
                    "errors": errors,
                }
            ],
            payloads,
        )

    def test_succeeded_loading_payload_keeps_name_and_status(self):
        payloads: list[dict] = []
        sink = MaaResourceEventSink(payloads.append)
        detail = ResourceEventSink.ResourceLoadingDetail(
            res_id=3, path="C:/bundle/pipeline", type="bundle", hash=""
        )

        sink.on_resource_loading(Mock(spec=Resource), NotificationType.Succeeded, detail)

        self.assertEqual(
            [
                {
                    "name": "resource",
                    "status": 2,
                    "res_id": 3,
                    "path": "C:/bundle/pipeline",
                    "errors": None,
                }
            ],
            payloads,
        )


class MaaContextSinkRawForwardingTests(unittest.TestCase):
    def setUp(self):
        self.payloads: list[dict] = []
        self.context = Mock(spec=Context)
        self.sink = MaaContextSink(self.payloads.append)

    def test_forwards_node_transition(self):
        details = {
            "task_id": 1,
            "from": "NodeA",
            "to": "NodeB",
            "reason": "matched",
        }
        self.sink.on_raw_notification(self.context, "Node.Transition", details)

        self.assertEqual(
            [{"name": "node", "message": "Node.Transition", "details": details}],
            self.payloads,
        )

    def test_forwards_context_task_messages(self):
        details = {"task_id": 1, "entry": "Entry", "reason": "completed"}
        self.sink.on_raw_notification(self.context, "Context.Task.Succeeded", details)

        self.assertEqual(
            [
                {
                    "name": "node",
                    "message": "Context.Task.Succeeded",
                    "details": details,
                }
            ],
            self.payloads,
        )

    def test_ignores_unrelated_messages(self):
        self.sink.on_raw_notification(
            self.context, "Controller.Action.Succeeded", {"task_id": 1}
        )

        self.assertEqual([], self.payloads)


if __name__ == "__main__":
    unittest.main()
