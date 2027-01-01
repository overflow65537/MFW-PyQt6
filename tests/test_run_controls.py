"""Pure display policy and single delivery of commands, without a window or Core."""

import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

import pytest

from app.desktop.contracts import RuntimeSnapshot, RuntimeState, StartResult
from app.desktop.signals import ViewSignalBus
from app.presentation.task.run_controls import RunControlsViewModel, derive_run_controls


@pytest.mark.parametrize(
    "phase, action, enabled, editable",
    [
        ("idle", "start", True, True),
        ("starting", "stop", True, False),
        ("running", "stop", True, False),
        ("stopping", "stop", False, False),
        ("finishing", "stop", False, False),
        ("failed", "start", True, True),
    ],
)
def test_run_state_table(phase, action, enabled, editable):
    running = frozenset() if editable else frozenset({"A"})
    state = derive_run_controls(RuntimeSnapshot("A", RuntimeState(phase), running))
    assert (state.action, state.enabled, state.editable) == (action, enabled, editable)
    assert state.running == running
    assert state.can_manage_configs is editable


def test_recovery_is_independent_of_editor_and_foreign_configurations():
    for phase in (RuntimeState.IDLE, RuntimeState.FAILED):
        failed = derive_run_controls(
            RuntimeSnapshot("A", phase, unavailable="restart_required")
        )
        assert (
            failed.editable
            and not failed.enabled
            and failed.reason == "restart_required"
        )
    missing = derive_run_controls(RuntimeSnapshot(""))
    assert not missing.editable and not missing.enabled and missing.can_manage_configs
    drift = derive_run_controls(RuntimeSnapshot("B", running=frozenset({"B"})))
    assert not drift.editable and not drift.enabled


class RunControlsTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.events = ViewSignalBus()
        self.runtime = Mock()
        self.runtime.snapshot.side_effect = lambda: self.value
        self.runtime.request_start = AsyncMock(return_value=StartResult("A", True))
        self.runtime.stop = AsyncMock(return_value=True)
        self.value = RuntimeSnapshot("A")
        self.vm = RunControlsViewModel(self.runtime, self.events)
        self.states = []
        self.failures = []
        self.vm.changed.connect(self.states.append)
        self.vm.rejected.connect(lambda *x: self.failures.append(x))
        self.vm.bind()

    async def test_refresh_uses_the_selection_after_synchronous_listeners(self):
        def select_other(state):
            if state.config_id == "A":
                self.value = RuntimeSnapshot("B")
                self.events.config_changed.emit("B")

        self.vm.changed.connect(select_other)
        self.value = RuntimeSnapshot("A", RuntimeState.RUNNING, frozenset({"A"}))
        assert self.vm.refresh().config_id == "B"
        self.runtime.request_start.assert_not_called()
        self.runtime.stop.assert_not_called()

    async def test_duplicate_bind_stale_click_and_duplicate_submit(self):
        self.vm.bind()
        self.events.config_changed.emit("A")
        assert len(self.states) == 1
        self.value = RuntimeSnapshot("B")
        self.vm.click()
        assert self.states[-1].config_id == "B"
        self.runtime.request_start.assert_not_called()
        self.value = RuntimeSnapshot("A")
        self.events.config_changed.emit("A")
        task = self.vm.click()
        assert task is not None
        self.vm.click()
        assert not self.states[-1].enabled
        await task
        self.runtime.request_start.assert_awaited_once_with("A", clear_logs=True)
        assert self.states[-1].enabled

    async def test_pending_start_allows_stop_and_receipt_cannot_change_other_config(
        self,
    ):
        ready = asyncio.Event()

        async def start(config_id, **_):
            self.value = RuntimeSnapshot("A", RuntimeState.STARTING, frozenset({"A"}))
            self.events.runtime_state_changed.emit("A", "starting")
            await ready.wait()
            return StartResult(config_id, True)

        self.runtime.request_start.side_effect = start
        start_a = self.vm.click()
        assert start_a is not None
        await asyncio.sleep(0)
        assert self.states[-1].action == "stop" and self.states[-1].enabled
        stop = self.vm.click()
        assert stop is not None
        await stop
        self.runtime.stop.assert_awaited_once()
        self.value = RuntimeSnapshot("B", multi=True, running=frozenset({"A"}))
        self.events.config_changed.emit("B")
        old_count = len(self.states)
        ready.set()
        await start_a
        assert len(self.states) == old_count and self.states[-1].action == "start"

    async def test_cancel_exception_and_rejections_release_submission_once(self):
        task = self.vm.click()
        assert task is not None
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert self.states[-1].enabled and not self.failures
        self.runtime.request_start.side_effect = [
            StartResult("A", False, "CONFIG_BUSY", notified=True),
            StartResult("A", False, "missing"),
            RuntimeError("mock"),
        ]
        for _ in range(3):
            task = self.vm.click()
            assert task is not None
            await asyncio.gather(task, return_exceptions=True)
            assert self.states[-1].enabled
        assert self.failures == [("A", "missing"), ("A", "failed")]

    async def test_menu_commands_and_home_bind_before_navigation(self):
        from app.desktop.contracts import EditorTarget

        target = EditorTarget("A", 5)
        command = self.vm.start(target, "T", False)
        assert command is not None
        await command
        self.runtime.request_start.assert_awaited_with(
            "A", "T", start_task_id=None, target=target
        )
        command = self.vm.start(target, "T", True)
        assert command is not None
        await command
        self.runtime.request_start.assert_awaited_with(
            "A", None, start_task_id="T", target=target
        )
        command = self.vm.start()
        assert command is not None
        self.value = RuntimeSnapshot("B")
        self.events.config_changed.emit("B")
        await command
        self.runtime.request_start.assert_awaited_with(
            "A", None, start_task_id=None, target=None
        )
        assert self.vm.start(target, "T") is None
        assert self.runtime.request_start.await_count == 3
