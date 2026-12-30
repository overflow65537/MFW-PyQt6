"""Isolated, on-disk configuration fixture shared by Core and CLI contract tests."""

import asyncio
import json
from pathlib import Path
import tempfile
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

import numpy as np

from app.core.core import Core
from app.core.config.repository import JsonConfigRepository
from app.core.item import TaskItem, ConfigItem
from app.core.runner.executors import ExecutionPools
from app.core.runner.maafw import TaskRunResult, MaaFW
from app.core.utils.resource_run_confirm import acknowledge_resource_run


def write_case(root: Path, key="A", tasks=None, *, trusted=True, interface=None):
    bundle = root / f"bundle {key}"
    (bundle / "res").mkdir(exist_ok=True, parents=True)
    spec = {
        "name": f"project {key}",
        "version": "v1.0.0",
        "controller": [
            {"name": "Offline", "type": "Custom", "custom": {"library": "mock.dll"}}
        ],
        "resource": [{"name": "Default", "path": ["res"]}],
        "task": [{"name": "Daily", "entry": "Entry" + key}],
        "option": {},
        **(interface or {}),
    }
    (bundle / "interface.json").write_text(json.dumps(spec), encoding="utf-8")
    repo = JsonConfigRepository.at(root)
    main = (
        repo.load_main_config()
        if repo.main_config_path.exists()
        else {
            "curr_config_id": "B",
            "config_list": [],
            "bundle": {},
        }
    )
    if key not in main["config_list"]:
        main["config_list"].append(key)
    main["bundle"][key] = {"name": key, "path": bundle.name}
    config = ConfigItem(
        f"测试 {key}",
        key,
        [
            TaskItem(
                "Controller",
                "Controller",
                True,
                {
                    "controller_type": "Offline",
                    "Offline": {"trust_custom_controller": True},
                },
            ),
            TaskItem("Resource", "Resource", True, {"resource": "Default"}),
            *(tasks if tasks is not None else [TaskItem("Daily", "T", True, {})]),
        ],
        [],
        key,
    )
    repo.save_config(key, config.to_dict())
    repo.save_main_config(main)
    if trusted:
        acknowledge_resource_run({"name": spec["name"]}, root)
    return repo


def fake_native():
    fw = Mock(spec=MaaFW)
    fw.aborted = False
    fw.screencap_test.return_value = np.zeros((8, 12, 3), np.uint8)
    fw.run_task.return_value = TaskRunResult.SUCCEEDED
    fw.has_cached_image_error.return_value = False
    return fw


class CoreCase(IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repo = JsonConfigRepository.at(self.root)
        self.pools = ExecutionPools(2)
        self.addCleanup(self.pools.close)
        self.events = []
        self.native = fake_native()
        self.core = self.make_core("A", native=self.native)

    def make_core(self, key="A", **kwargs):
        kwargs.setdefault("native", fake_native())
        kwargs.setdefault("on_event", self.events.append)
        core = Core(key, workdir=self.root, pools=self.pools, repo=self.repo, **kwargs)
        self.addAsyncCleanup(core.close)
        return core

    def write(self, tasks=None, **kwargs):
        write_case(self.root, tasks=tasks, **kwargs)

    def data(self, kind):
        return [event.data for event in self.events if event.kind == kind]

    async def wait_for(self, flag):
        self.assertTrue(await asyncio.to_thread(flag.wait, 3))
