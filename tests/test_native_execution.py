"""Real MaaFw tasks using a controller with no device or input access."""

from concurrent.futures import ThreadPoolExecutor
import gc
import json
import os
from pathlib import Path
import sys
import threading
from unittest.mock import patch

import numpy as np
import pytest
import psutil
from maa.controller import CustomController

from app.core.model import CoreError
from app.core.plan import DeviceSpec
from app.core.runner.maafw import MaaFW, TaskRunResult, configure_process


class OfflineController(CustomController):
    def connect(self):
        return True

    def request_uuid(self):
        return f"offline-{id(self)}"

    def screencap(self):
        return np.zeros((720, 1280, 3), np.uint8)

    def refuse(self, *args, **kwargs):
        return False

    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = refuse
    click_key = input_text = key_down = key_up = refuse


def prepare(folder, emit=None):
    folder.mkdir(parents=True, exist_ok=True)
    pipeline = folder / "resource/pipeline"
    pipeline.mkdir(parents=True, exist_ok=True)
    base = dict(recognition="DirectHit", action="DoNothing", pre_delay=0, post_delay=0)
    nodes = {
        "Start": dict(base, next=["Hold"]),
        "Hold": dict(base, post_delay=3500),
        "Check": base,
        "Probe": dict(
            base, action={"type": "Custom", "param": {"custom_action": "ProbeAction"}}
        ),
    }
    (pipeline / "probe.json").write_text(json.dumps(nodes), encoding="utf-8")
    configure_process(folder)
    fw = MaaFW(emit)
    fw.begin_run(threading.Event())
    assert fw.load_resource(folder / "resource", -2)
    assert fw._connect_controller(OfflineController(), "offline")
    return fw


def test_failed_capture_never_reuses_the_last_successful_image(tmp_path):
    fw = prepare(tmp_path)
    try:
        image = fw.screencap_test()
        assert image is not None and image.size > 0

        assert isinstance(fw.controller, OfflineController)
        with patch.object(
            fw.controller, "screencap", side_effect=RuntimeError("test window closed")
        ):
            assert fw.screencap_test() is None
    finally:
        fw.release()


def test_two_native_tasks_can_be_stopped_without_spare_task_workers(tmp_path):
    started = [threading.Event(), threading.Event()]

    def notify(i, event):
        if event.get("name") == "node" and event["details"].get("name") == "Hold":
            started[i].set()

    native = [prepare(tmp_path / str(i), lambda e, i=i: notify(i, e)) for i in range(2)]
    try:
        with ThreadPoolExecutor(2) as tasks, ThreadPoolExecutor(1) as control:
            jobs = [tasks.submit(fw.run_task, "Start") for fw in native]
            assert all(event.wait(6) for event in started)
            stops = [control.submit(fw.request_stop) for fw in native]
            for stop in stops:
                stop.result(timeout=3)
            for fw in native:
                fw.request_stop()
                assert fw._stop_job is not None
            assert [j.result(timeout=6) for j in jobs] == [TaskRunResult.CANCELLED] * 2
            for fw in native:
                fw.wait_stopped()
                assert fw.tasker is not None
                assert not fw.tasker.running
    finally:
        for fw in native:
            fw.release()
    assert all(fw.tasker is fw.controller is fw.resource is None for fw in native)


def test_natural_completion_does_not_post_stop_or_break_monitor(tmp_path):
    events = []
    fw = prepare(tmp_path, events.append)
    try:
        assert fw.run_task("Check") is TaskRunResult.SUCCEEDED
        assert fw.run_task("Check") is TaskRunResult.SUCCEEDED
        fw.release(keep_controller=True)
        assert fw.controller is not None
        image = fw.screencap_test()
        assert image is not None and image.shape == (720, 1280, 3)
        assert any(e.get("name") == "node" for e in events)
        assert fw._stop_job is None
    finally:
        fw.release()


SOURCE = """
import os, json, sys
from pathlib import Path
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
import helper

@AgentServer.custom_action("ProbeAction")
class Action(CustomAction):
    def run(self, context, argv):
        helper.count += 1
        Path("received.json").write_text(json.dumps([
            os.getpid(), helper.label, helper.count, sys.argv[1], os.environ["PI_VERSION"],
            sys.argv[-1], sys.argv[0], __name__,
        ]))
        return True

if __name__ == "__main__":
    if not AgentServer.start_up(sys.argv[-1]):
        sys.exit(2)
    try:
        AgentServer.join()
    finally:
        AgentServer.shut_down()
"""


def test_agent_workers_run_original_scripts_in_isolation(tmp_path, monkeypatch):
    if executable := os.environ.get("MFW_TEST_EXECUTABLE"):
        # Keep the native client and default IPC, run both servers in the built exe.
        binary = str(Path(executable).resolve(strict=True))
        monkeypatch.delenv("PYTHONPATH", raising=False)
        monkeypatch.setattr("app.core.runner.agents.worker_launcher", lambda: [binary])
    labels = ["A", "B"]
    workers = []
    entries = (
        {
            "embedded": True,
            "child_exec": "python",
            "child_args": [
                "-u",
                "{PROJECT_DIR}/中文 agent/main.py",
                "value with spaces",
            ],
            "timeout": 10,
        },
    )
    try:
        for name in labels:
            root = tmp_path / name
            folder = root / "中文 agent"
            folder.mkdir(parents=True)
            (folder / "main.py").write_text(SOURCE, encoding="utf-8", newline="\n")
            (folder / "helper.py").write_text(f"count = 0\nlabel = '{name}'")
            events = []
            fw = prepare(root, events.append)
            workers.append((fw, events))
            try:
                fw.start_agents(entries, DeviceSpec(root, {}, {}, {}), "v1", "en_us")
            except CoreError as exc:
                pytest.fail(f"{exc.code}: {exc.data}, worker events: {events!r}")
        with ThreadPoolExecutor(2) as pool:
            results = [pool.submit(f.run_task, "Probe") for f, _ in workers]
            assert all(r.result(timeout=10) is TaskRunResult.SUCCEEDED for r in results)
        first, second = workers
        first[0].release()
        assert second[0].run_task("Probe") is TaskRunResult.SUCCEEDED
        seen = []
        for name, count in zip(labels, (1, 2)):
            root = tmp_path / name
            received = json.loads((root / "received.json").read_text())
            assert received[0] != os.getpid()
            assert received[1:5] == [name, count, "value with spaces", "v1"]
            assert received[6:] == [str(root / "中文 agent/main.py"), "__main__"]
            assert (root / "中文 agent/main.py").read_text(encoding="utf-8") == SOURCE
            seen.append(received)
        assert seen[0][0] != seen[1][0]
        assert seen[0][5] != seen[1][5]
    finally:
        for fw, _ in workers:
            fw.release()
    for _, events in workers:
        assert [e["returncode"] for e in events if e["name"] == "agent_exit"] == [0]


def test_core_owns_native_tasks_manual_preview_and_actual_stop(tmp_path):
    import asyncio
    from unittest.mock import patch
    from core_case import write_case
    from app.core.core import Core
    from app.core.model import Outcome
    from app.core.runner.executors import ExecutionPools

    write_case(tmp_path, interface={"task": [{"name": "Daily", "entry": "Loop"}]})
    pipeline = tmp_path / "bundle A/res/pipeline"
    pipeline.mkdir()
    data = {
        "Loop": dict(
            recognition="DirectHit", action="DoNothing", pre_delay=0, post_delay=3000
        )
    }
    (pipeline / "sample.json").write_text(json.dumps(data))

    async def execute():
        active = asyncio.Event()
        events = []

        def observe(event):
            events.append(event)
            if event.kind == "native" and event.data["payload"]["name"] == "node":
                active.set()

        with (
            ExecutionPools(1) as pools,
            patch.object(
                CustomController,
                "from_library",
                side_effect=lambda *_: OfflineController(),
            ) as factory,
        ):
            core = Core("A", workdir=tmp_path, pools=pools, on_event=observe)
            try:
                manual = await core.monitor()
                preview = await asyncio.wait_for(manual.next_frame(), 3)
                running = asyncio.create_task(core.run())
                await asyncio.wait_for(active.wait(), 4)
                assert (
                    await manual.next_frame()
                ).connection_id == preview.connection_id
                result = await asyncio.wait_for(core.stop(), 5)
                assert result is await running
                assert result is not None
                assert result.outcome == Outcome.CANCELLED
                assert result.tasks[0].native_outcome == "cancelled"
                assert result.cleanup_errors == ()
                assert (
                    await asyncio.wait_for(manual.next_frame(), 4)
                ).connection_id == preview.connection_id
                factory.assert_called_once()
                await manual.close()
                assert not core.connection_id
                assert not any(e.kind == "preview_failed" for e in events)
            finally:
                await core.close()

    asyncio.run(execute())


def _script(root, name, source, *, embedded=True):
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "main.py").write_text(source, encoding="utf-8", newline="\n")
    (folder / "helper.py").write_text(f"count=0\nlabel='{name}'")
    return {
        "child_exec": sys.executable,
        "embedded": embedded,
        "timeout": 10,
        "child_args": ["-u", f"{name}/main.py", "arg"],
    }


def test_mixed_agents_share_the_native_resource_and_close_independently(tmp_path):
    messages = []
    fw = prepare(tmp_path, messages.append)
    entries = (
        _script(
            tmp_path,
            "普通",
            SOURCE.replace("ProbeAction", "AnotherAction").replace(
                "received.json", "ordinary.json"
            ),
            embedded=False,
        ),
        _script(tmp_path, "内置", SOURCE),
    )
    try:
        fw.start_agents(entries, DeviceSpec(tmp_path, {}, {}, {}), "v2", "en_us")
        assert fw.run_task("Probe") == TaskRunResult.SUCCEEDED
        assert (
            fw.run_task(
                "Probe",
                {
                    "Probe": {
                        "action": {
                            "type": "Custom",
                            "param": {"custom_action": "AnotherAction"},
                        }
                    }
                },
            )
            == TaskRunResult.SUCCEEDED
        )
        for filename, name in [("ordinary", "普通"), ("received", "内置")]:
            row = json.loads((tmp_path / f"{filename}.json").read_text())
            assert row[1:5] == [name, 1, "arg", "v2"]
    finally:
        fw.release()
    assert [e["returncode"] for e in messages if e["name"] == "agent_exit"] == [0, 0]


@pytest.mark.parametrize(
    "bad_script,diagnostic",
    [
        (
            "import mfw_test_module_does_not_exist",
            "missing module mfw_test_module_does_not_exist",
        ),
        (
            "from maa.resource import resource\n@resource.custom_action('Test')\nclass Test: pass",
            "restore the original Agent scripts",
        ),
    ],
)
def test_worker_error_reaps_partially_started_entries(tmp_path, bad_script, diagnostic):
    messages = []
    fw = prepare(tmp_path, messages.append)
    entries = (
        _script(tmp_path, "valid", SOURCE),
        _script(tmp_path, "旧版", bad_script),
    )
    try:
        with pytest.raises(CoreError) as raised:
            fw.start_agents(entries, DeviceSpec(tmp_path, {}, {}, {}), "v2", "en_us")
        assert raised.value.code == "AGENT_EXITED"
        assert any(
            diagnostic in e.get("details", "")
            and "main.py" in e["details"]
            and e.get("index") == 1
            for e in messages
            if e["name"] == "agent"
        )
        assert (tmp_path / "旧版/main.py").read_text(encoding="utf-8") == bad_script
        assert [e["returncode"] for e in messages if e["name"] == "agent_exit"] == [
            1,
            0,
        ]
        del raised
    finally:
        fw.release()
    gc.collect()


def test_stop_during_slow_agent_import_does_not_wait_for_handshake_timeout(tmp_path):
    ready = threading.Event()
    fw = prepare(
        tmp_path, lambda e: ready.set() if e.get("details") == "loading" else None
    )
    entry = _script(
        tmp_path,
        "loading",
        """import os, time
open('pid.txt','w').write(str(os.getpid()))
print("loading", flush=True)
time.sleep(15)
""",
    )
    try:
        with ThreadPoolExecutor(1) as pool:
            start = pool.submit(
                fw.start_agents,
                (entry,),
                DeviceSpec(tmp_path, {}, {"agent_timeout": -1}, {}),
                "v",
                "zh_cn",
            )
            assert ready.wait(8)
            pid = int((tmp_path / "pid.txt").read_text())
            fw.request_stop()
            with pytest.raises(CoreError) as raised:
                start.result(4)
            assert raised.value.code == "CANCELLED"
            assert not psutil.pid_exists(pid)
    finally:
        fw.release()


def test_stopping_agent_task_does_not_race_the_native_stop_dispatcher(tmp_path):
    """MaaTaskerPostStop emits its own events after the original job returns."""
    ready = threading.Event()
    messages = []

    def receive(event):
        messages.append(event)
        if (
            event.get("name") == "node"
            and event.get("message") == "Node.Action.Succeeded"
        ):
            ready.set()

    fw = prepare(tmp_path, receive)
    entry = _script(tmp_path, "agent", SOURCE)
    try:
        fw.start_agents((entry,), DeviceSpec(tmp_path, {}, {}, {}), "v", "zh_cn")
        with ThreadPoolExecutor(2) as pool:
            task = pool.submit(fw.run_task, "Probe", {"Probe": {"post_delay": 6000}})
            assert ready.wait(5)
            pool.submit(fw.request_stop).result(3)
            assert task.result(6) == TaskRunResult.CANCELLED
            assert fw._task_sinks is not None
            fw.wait_stopped()
            assert fw.tasker is not None
            assert not fw.tasker.running
    finally:
        fw.release()
    assert fw._task_sinks is None
    assert [e["returncode"] for e in messages if e["name"] == "agent_exit"] == [0]


def test_abrupt_owner_exit_does_not_leave_an_embedded_agent(tmp_path):
    import subprocess

    # Exit without running Python finalizers or invoking the ordinary disconnect.
    owner = """
from pathlib import Path
import os
from test_native_execution import prepare, _script, DeviceSpec, SOURCE
root = Path.cwd()
fw = prepare(root)
entry = _script(root, 'agent', SOURCE)
fw.start_agents((entry,), DeviceSpec(root, {}, {}, {}), 'v1', 'en_us')
fw.run_task('Probe')
os._exit(19)
"""
    tests = Path(__file__).resolve().parent
    result = subprocess.run(
        [sys.executable, "-c", owner],
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join(map(str, (tests, tests.parent))),
        },
        cwd=tmp_path,
        timeout=30,
        capture_output=True,
    )
    assert result.returncode == 19, result.stderr[-900:]
    pid = json.loads((tmp_path / "received.json").read_text())[0]
    try:
        worker = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    worker.wait(8)
