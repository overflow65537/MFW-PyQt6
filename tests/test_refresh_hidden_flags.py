from core_case import CoreCase


import unittest


from app.common.constants import _CONTROLLER_, _RESOURCE_
from app.core.item import TaskItem
from app.desktop.task_service import TaskService


def _make_task(name: str, item_id: str = "", **options) -> TaskItem:
    return TaskItem(
        name=name,
        item_id=item_id or TaskItem.generate_id(),
        is_checked=True,
        task_option=dict(options),
    )


INTERFACE = {
    "task": [
        {"name": "超弦空间(深渊)", "controller": ["桌面端"]},
        {"name": "家园打工"},
    ]
}


class RefreshHiddenFlagsTests(unittest.TestCase):
    """回归测试：运行时快照必须重算 is_hidden，否则“界面隐藏的任务仍被执行”。"""

    def _service(
        self, current_tasks: list[TaskItem], interface: dict | None = None
    ) -> TaskService:
        # 只构造被测逻辑所需的字段，避免依赖 Qt 信号与磁盘配置。
        service = TaskService.__new__(TaskService)
        service.interface = INTERFACE if interface is None else interface
        service.current_tasks = current_tasks
        return service

    def _snapshot(self) -> tuple[TaskService, list[TaskItem]]:
        controller = _make_task("控制器", _CONTROLLER_, controller_type="MuMuPlayer")
        resource = _make_task("资源", _RESOURCE_, resource="B服")
        abyss = _make_task("超弦空间(深渊)")
        home = _make_task("家园打工")
        tasks = [controller, resource, abyss, home]
        return self._service(tasks), tasks

    def test_snapshot_tasks_get_hidden_flag_recomputed(self):
        service, tasks = self._snapshot()
        # 快照由配置反序列化而来，is_hidden 一律是默认 False
        self.assertFalse(any(t.is_hidden for t in tasks))

        service.refresh_hidden_flags(tasks)

        abyss = next(t for t in tasks if t.name == "超弦空间(深渊)")
        home = next(t for t in tasks if t.name == "家园打工")
        self.assertTrue(abyss.is_hidden)
        self.assertFalse(home.is_hidden)
        self.assertFalse(any(t.is_hidden for t in tasks if t.is_base_task()))

    def test_passed_tasks_are_refreshed_not_current_tasks(self):
        service, current = self._snapshot()
        snapshot = [
            _make_task("控制器", _CONTROLLER_, controller_type="MuMuPlayer"),
            _make_task("资源", _RESOURCE_, resource="B服"),
            _make_task("超弦空间(深渊)"),
        ]

        service.refresh_hidden_flags(snapshot)

        self.assertTrue(snapshot[2].is_hidden)
        self.assertFalse(any(t.is_hidden for t in current))

    def test_default_call_still_refreshes_current_tasks(self):
        service, current = self._snapshot()

        service.refresh_hidden_flags()

        abyss = next(t for t in current if t.name == "超弦空间(深渊)")
        self.assertTrue(abyss.is_hidden)

    def test_matching_controller_keeps_task_visible(self):
        service = self._service([])
        controller = _make_task("控制器", _CONTROLLER_, controller_type="桌面端")
        abyss = _make_task("超弦空间(深渊)")

        service.refresh_hidden_flags([controller, abyss])

        self.assertFalse(abyss.is_hidden)

    def test_interface_argument_overrides_service_interface(self):
        """runner 必须能用自己 bundle 的 interface 判定，而不是全局 interface。"""
        service = self._service([], interface=INTERFACE)
        controller = _make_task("控制器", _CONTROLLER_, controller_type="MuMuPlayer")
        abyss = _make_task("超弦空间(深渊)")
        bundle_interface = {
            "task": [{"name": "超弦空间(深渊)", "controller": ["MuMuPlayer"]}]
        }

        service.refresh_hidden_flags([controller, abyss], interface=bundle_interface)

        self.assertFalse(abyss.is_hidden)

    def test_interface_argument_can_still_hide_task(self):
        service = self._service(
            [],
            interface={
                "task": [{"name": "超弦空间(深渊)", "controller": ["MuMuPlayer"]}]
            },
        )
        controller = _make_task("控制器", _CONTROLLER_, controller_type="MuMuPlayer")
        abyss = _make_task("超弦空间(深渊)")

        service.refresh_hidden_flags([controller, abyss], interface=INTERFACE)

        self.assertTrue(abyss.is_hidden)

    def test_dict_option_values_are_supported(self):
        """历史配置里 controller_type/resource 可能是 {"value": ...}。"""
        service = self._service([])
        controller = _make_task(
            "控制器", _CONTROLLER_, controller_type={"value": "桌面端"}
        )
        abyss = _make_task("超弦空间(深渊)")

        service.refresh_hidden_flags([controller, abyss])
        self.assertFalse(abyss.is_hidden)

        controller = _make_task(
            "控制器", _CONTROLLER_, controller_type={"value": "MuMuPlayer"}
        )
        service.refresh_hidden_flags([controller, abyss])
        self.assertTrue(abyss.is_hidden)

    def test_dict_resource_value_is_supported(self):
        service = self._service(
            [],
            interface={"task": [{"name": "超弦空间(深渊)", "resource": ["B服"]}]},
        )
        abyss = _make_task("超弦空间(深渊)")

        service.refresh_hidden_flags(
            [_make_task("资源", _RESOURCE_, resource={"value": "B服"}), abyss]
        )
        self.assertFalse(abyss.is_hidden)

        service.refresh_hidden_flags(
            [_make_task("资源", _RESOURCE_, resource={"value": "C服"}), abyss]
        )
        self.assertTrue(abyss.is_hidden)

    def test_explicit_tasks_do_not_fall_back_to_current_tasks(self):
        """显式传入任务列表时，base 任务缺失不能去读 current_tasks。"""
        current = [
            _make_task("控制器", _CONTROLLER_, controller_type="MuMuPlayer"),
            _make_task("资源", _RESOURCE_, resource="B服"),
        ]
        service = self._service(current)
        abyss = _make_task("超弦空间(深渊)")

        # 快照里没有 base 任务：应视为“不过滤”，而不是借用 current_tasks 的控制器
        service.refresh_hidden_flags([abyss])

        self.assertFalse(abyss.is_hidden)



class RuntimeRefreshCallSiteTests(CoreCase):
    async def test_runtime_uses_requested_bundle_for_hidden_tasks(self):
        self.write()
        self.write(key="B",interface={"task":[
            {"name":"Daily","entry":"EntryB","controller":["Other"]}
        ]})
        b=self.make_core("B")
        self.assertEqual((await b.run()).outcome,"skipped")
        self.assertTrue((await self.core.run()).ok)
        self.native.run_task.assert_called_once_with("EntryA",{})
