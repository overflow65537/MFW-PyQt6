"""Exercise the complete desktop and qasync loop in a disposable child process."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


def _run_desktop(tmp_path, *args):
    child = subprocess.run(
        [sys.executable, "-u", str(Path(__file__).resolve()), *args],
        cwd=tmp_path,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=70,
        encoding="utf8",
        errors="replace",
    )
    assert child.returncode == 0, child.stdout[-7000:]
    assert "GUI CLOSED True 0" in child.stdout
    return child.stdout


def test_window_background_confirmation_preview_cli_conflict_and_close(tmp_path):
    assert "GUI RUNS OK cancelled succeeded" in _run_desktop(tmp_path)


@pytest.mark.parametrize("mode", ["direct-qt", "ipc", "double-close"])
def test_shutdown_with_running_preview(tmp_path, mode):
    assert f"SAFE EXIT {mode}" in _run_desktop(tmp_path, mode)


def test_direct_run_switches_and_dispatches_once(tmp_path):
    assert "STARTUP A ONCE" in _run_desktop(tmp_path, "startup")


def test_developer_entry_reuses_commands_and_replays_tutorial(tmp_path):
    assert "DEVELOPER OK" in _run_desktop(tmp_path, "developer")


def _exercise_window():
    import asyncio
    import faulthandler
    import json
    import threading
    import time
    import traceback
    from unittest.mock import patch

    faulthandler.enable()
    faulthandler.dump_traceback_later(55)
    verify = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(verify))
    root = Path.cwd()
    import qasync
    from core_case import fake_native, write_case
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import Theme, setTheme

    from app.core.runner.maafw import TaskRunResult
    from app.core.utils.resource_run_confirm import (
        acknowledge_resource_run,
        is_resource_run_acknowledged,
    )
    from mfw_cli import parse_startup_cli

    identities = {
        key: {"name": f"project {key}", "github": f"https://github.com/test/{key}"}
        for key in "AB"
    }
    repo = None
    for key, identity in identities.items():
        repo = write_case(root, key, trusted=False, interface=identity)
    acknowledge_resource_run(identities["A"], root)
    assert repo is not None
    entry = repo.load_main_config()
    entry["curr_config_id"] = "B" if "startup" in sys.argv else "A"
    repo.save_main_config(entry)
    config = root / "config/config.json"
    settings = json.loads(config.read_text(encoding="utf8"))
    settings.update(
        {
            "Update": {"auto_update": False},
            # Old preferences must not expose developer controls at normal startup.
            "Dev": {"enable_test_interface_page": True},
            "Compatibility": {"multi_instance_enabled": True},
            "Privacy": {"telemetry_enabled": False},
            "General": {"special_task_tutorial_shown": True},
            "Task": {"monitor_auto_start": True, "monitor_capture_fps": 5},
        }
    )
    config.write_text(json.dumps(settings), encoding="utf8")
    app = QApplication([])
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    errors = []

    def report(*a):
        traceback.print_exception(*a)
        errors.append(str(a[1]))

    sys.excepthook = report

    def errhandler(loop, ctx):
        print("UNHANDLED", ctx, file=sys.stderr)
        if ctx.get("exception"):
            traceback.print_exception(ctx["exception"])
        errors.append(str(ctx.get("message")))

    loop.set_exception_handler(errhandler)
    from types import SimpleNamespace

    from update_http import github, response

    from app.common.config import cfg, qconfig
    from app.core.item import TaskItem
    from app.desktop.contracts import UpdateSource
    from app.view.main_window.assembly import create_window, dispose_window
    from app.view.task_interface.components.list_item import TaskListItem
    from app.view.task_interface.components.list_widget import TaskDragListWidget
    from app.view.task_interface.components.logoutput_widget import LogoutputWidget
    from app.view.task_interface.components.monitor_widget import MonitorWidget
    from app.widget.resource_run_confirm_dialog import ResourceRunConfirmDialog

    def create():
        fw = fake_native()
        arrived = threading.Event()
        stop = threading.Event()

        def run(*args):
            arrived.set()
            stop.wait(35)
            return TaskRunResult.SUCCEEDED

        fw.run_task.side_effect = run
        fw.request_stop.side_effect = stop.set
        return fw, arrived, stop

    a, b = create(), create()
    print("GUI LOADING", flush=True)

    async def wait_for(predicate, label, timeout=8):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return
            await asyncio.sleep(0.05)
        raise AssertionError("timeout " + label)

    success = False
    mode = sys.argv[1] if len(sys.argv) > 1 else ""

    async def run():
        nonlocal success
        try:
            await asyncio.sleep(0.8)
            c = w.service_coordinator
            print(
                "GUI OPEN",
                c.runtime.config_id,
                c.get_running_config_ids(),
                cfg.get(cfg.multi_instance_enabled),
                flush=True,
            )
            assert c.runtime.config_id == "A"
            assert hasattr(w.pages, "test") == (mode == "developer")
            if mode == "developer":
                w.routes.open("test")
                debug = w.pages.test
                await wait_for(lambda: debug.isVisible(), "developer page")
                debug.switch_button.click()
                await wait_for(lambda: debug.target.config_id == "B", "debug B")
                debug.switch_button.click()
                await wait_for(lambda: debug.target.config_id == "A", "debug A")
                debug.run_button.click()
                debug.run_button.click()
                await wait_for(a[1].is_set, "started via developer page")
                assert not debug.run_button.isEnabled()
                a[0].run_task.assert_called_once()
                await wait_for(debug.restart_button.isEnabled, "ready to restart")
                debug.restart_button.click()
                debug.restart_button.click()
                await wait_for(
                    lambda: a[0].run_task.call_count == 2 and not c.runtime.is_running,
                    "one restart after stop",
                )
                assert debug.log_view.toPlainText()
                assert debug.run_button.isEnabled()
                b[0].run_task.assert_not_called()
                debug.replay_button.click()
                await wait_for(lambda: w.tutorial.overlay is not None, "tutorial")
                first = w.tutorial.overlay
                debug.replay_button.click()
                await wait_for(
                    lambda: w.tutorial.overlay is not None and w.tutorial.overlay is not first,
                    "replay from beginning",
                )
                print("DEVELOPER OK", flush=True)
                success = True
                w.close()
                return
            if mode == "startup":
                await wait_for(a[1].is_set, "CLI startup")
                await dispatcher.wait_idle()
                assert w.startup.outcome == "submitted"
                assert c.get_running_config_ids() == ["A"]
                a[0].run_task.assert_called_once()
                b[0].run_task.assert_not_called()
                print("STARTUP A ONCE", flush=True)
                success = True
                w.close()
                return
            rows = w.findChild(TaskDragListWidget)
            assert rows is not None
            await wait_for(
                lambda: rows.count() and not rows._loading_tasks, "task list"
            )
            if not mode:
                w.routes.open("schedule")
                await wait_for(lambda: c.schedules.loaded, "load schedules")
                w.routes.open("task")
                await wait_for(lambda: w.routes.is_current("task"), "back to tasks")
            # The fallback cover stays dark even when the application goes light.
            dashboard = w.pages.home
            dashboard._apply_hero_palette(None)
            assert w.appearance is not None
            w.appearance.set_mica(False)
            for theme in (Theme.DARK, Theme.LIGHT):
                setTheme(theme)
                background = w.backgroundColor
                assert isinstance(background, QColor)
                assert (background.lightness() < 128) == (theme == Theme.DARK)
                await asyncio.sleep(0)
                title = dashboard.title_label
                ink = title.palette().color(QPalette.ColorRole.WindowText)
                assert ink.lightness() > 200
                first = rows.itemWidget(rows.item(0))
                assert isinstance(first, TaskListItem)
                summary = first.option_label
                assert summary.font().pixelSize() == 11  # fits its 12 px row
            rows.setCurrentRow(rows.count() - 1)
            selected = rows.currentItem()
            selected_widget = rows.itemWidget(selected)
            assert isinstance(selected_widget, TaskListItem)
            current_id = selected_widget.task.item_id
            assert c.options.current_task_id == current_id
            assert c.tasks.insert(c.tasks.target, [TaskItem("Daily", "extra", False, {})])
            await wait_for(lambda: "extra" in rows._task_widgets, "task inserted")
            assert rows.currentItem() == selected
            assert c.options.current_task_id == current_id
            assert rows.delegate.selectedRows == {rows.currentRow()}
            assert c.tasks.remove(c.tasks.target, "extra")
            assert rows.delegate.selectedRows == {rows.currentRow()}
            task_page = w.pages.tasks
            start = task_page.start_bar.run_button
            modes = (w.pages.settings.compatibility.multi_instance_card,
                     w.pages.settings.compatibility.multi_resource_adaptation_card)
            assert all(card.isEnabled() for card in modes)
            with patch.object(c.runtime, "request_start", wraps=c.runtime.request_start) as submit:
                start.click()
                submit.assert_called_once_with("A", clear_logs=True)
            await wait_for(a[1].is_set, "A task")
            assert start.text() == task_page.tr("Stop") and start.isEnabled()
            assert not task_page.option_panel.option_stack.isEnabled()
            assert not any(card.isEnabled() for card in modes)
            preferences = config.read_bytes()
            assert not c.runtime.set_multi_instance(False)
            assert cfg.get(cfg.multi_instance_enabled)
            assert config.read_bytes() == preferences
            await wait_for(
                lambda: (
                    w.pages.monitor.is_monitoring
                    and w.pages.monitor.frame
                    and c.runtime.monitor.latest_frame is not None
                ),
                "A preview",
            )
            monitor = w.pages.monitor
            mini = w.findChild(MonitorWidget)
            assert mini is not None
            assert not monitor.preview_label.pixmap().isNull()
            preview = mini.preview_label.pixmap()
            assert preview is not None and not preview.isNull()
            print("A PREVIEW OK", flush=True)
            if mode:
                assert c.runtime.is_running
                success = True
                if mode == "direct-qt":
                    app.exit(0)
                elif mode == "ipc":
                    from app.ipc.protocol import IpcCommand, IpcRequest
                    result = dispatcher.submit(IpcRequest(IpcCommand.SHUTDOWN, {"reason": "test"}))
                    assert result.succeeded
                else:
                    w.close()
                    w.close()
                return
            assert c.select_config("B")
            assert start.text() == task_page.tr("Start") and start.isEnabled()
            assert not any(card.isEnabled() for card in modes)
            assert monitor.monitor_state is c.runtime.monitor
            assert monitor.preview_label.pixmap().isNull()
            preview = mini.preview_label.pixmap()
            assert preview is not None and preview.isNull()
            assert monitor._status_badge.text() == monitor.tr("Idle")
            settings_page = w.pages.settings.header
            await wait_for(
                lambda: (
                    w.pages.home.title_label.text() == "project B"
                    and settings_page.resource_name_label.text() == "project B"
                ),
                "dashboard and settings B",
            )
            # An existing bundle has no root Interface to move on startup.
            assert not c.migration.embedded
            bundle_path = c.configs.get_current_bundle()["path"]
            assert c.interface_path is not None and bundle_path is not None
            assert Path(c.interface_path).parent == Path(bundle_path).resolve()
            # A late check from A must not label B or save its changelog under B.
            finish_check.set()
            await wait_for(lambda: not c.updates.active, "A check drained")
            assert "v9.8.7" not in settings_page.version_label.text()
            settings_page.update_button.click()
            update = next(t for t in c.updates.active if t.source == UpdateSource.MANUAL)
            assert update.project == "project B"
            assert c.select_config("A")
            await wait_for(
                lambda: monitor.is_monitoring and monitor.frame, "A resumed"
            )
            await wait_for(
                lambda: (
                    rows.rows.current
                    and not rows._loading_tasks
                    and "T" in rows._task_widgets
                ),
                "running A rows restored",
            )
            row = rows._task_widgets["T"]
            logs = w.findChild(LogoutputWidget)
            assert logs is not None
            assert c.runtime.logs.entries[0].task_id is None
            assert logs._log_items[0]._data.task_name == logs.tr("System")
            assert not row.checkbox.isEnabled()
            assert not row.setting_button.isEnabled()
            assert "v9.8.7" in settings_page.version_label.text()
            assert update.directory == root / "bundle B"
            rows.deselect_all()
            assert not rows._bulk_toggle_queue
            # Use the official CLI client from the same work directory. A second A
            # must be refused immediately while the desktop is still responsive.
            import subprocess

            client = await asyncio.to_thread(
                subprocess.run,
                [
                    sys.executable,
                    "-c",
                    "from app.cli import run_cli;from pathlib import Path;raise SystemExit(run_cli(Path.cwd(), ['run','--config','A']))",
                ],
                capture_output=True,
                env={**os.environ, "PYTHONPATH": str(verify)},
                timeout=15,
            )
            assert client.returncode != 0 and b"CONFIG_BUSY" in client.stdout, client

            assert await c.run_configuration("B")

            def dialog():
                return next(
                    (
                        q
                        for q in w.findChildren(ResourceRunConfirmDialog)
                        if q.isVisible()
                    ),
                    None,
                )

            await wait_for(dialog, "B dialog")
            print("B DIALOG WHILE A VISIBLE", flush=True)
            prompt = dialog()
            assert prompt is not None
            prompt.yesButton.click()
            await wait_for(b[1].is_set, "B task")
            assert c.runtime.config_id == "A"
            assert is_resource_run_acknowledged(identities["B"], root)
            # Automatic monitoring uses the saved rate even without manual preview.
            cores = [c.get_runtime_context(key).core for key in "AB"]
            assert [core._device.fps for core in cores] == [5, 5]
            # A setting change also updates background instances.
            qconfig.set(cfg.monitor_capture_fps, 11)
            assert [core._device.fps for core in cores] == [11, 11]
            assert is_resource_run_acknowledged(identities["B"], root)
            assert c.select_config("B")
            await wait_for(
                lambda: (
                    w.pages.monitor.is_monitoring
                    and w.pages.monitor.frame
                    and c.runtime.monitor.latest_frame is not None
                ),
                "B preview",
            )
            assert set(c.get_running_config_ids()) == {"A", "B"}
            assert await c.runtime.stop()
            await wait_for(lambda: not c.runtime.is_running, "B stopped")
            assert c.get_running_config_ids() == ["A"]
            assert not any(card.isEnabled() for card in modes)
            await wait_for(lambda: not monitor.is_monitoring, "B preview stopped")
            await wait_for(
                lambda: (
                    rows.rows.current
                    and not rows._loading_tasks
                    and "T" in rows._task_widgets
                    and rows._task_widgets["T"].checkbox.isEnabled()
                ),
                "idle B rows editable",
            )
            assert rows._task_widgets["T"].setting_button.isEnabled()
            rows.deselect_all()
            assert rows._bulk_toggle_queue
            assert monitor.preview_label.pixmap().isNull()
            preview = mini.preview_label.pixmap()
            assert preview is not None and preview.isNull()
            assert c.select_config("A")
            assert not rows._bulk_toggle_queue
            await asyncio.sleep(0.25)
            await wait_for(
                lambda: (
                    w.pages.monitor.is_monitoring
                    and w.pages.monitor.frame
                    and c.runtime.monitor.latest_frame is not None
                ),
                "A preview back",
            )
            a[2].set()
            await wait_for(lambda: not c.runtime.is_running, "A complete")
            assert all(card.isEnabled() for card in modes)
            assert task_page.option_panel.option_stack.isEnabled()
            assert start.text() == task_page.tr("Start") and start.isEnabled()
            b_result = c.get_runtime_context("B").last_result
            a_result = c.get_runtime_context("A").last_result
            assert a_result is not None and b_result is not None
            print(
                "GUI RUNS OK",
                b_result.outcome,
                a_result.outcome,
                flush=True,
            )
            success = True
        except BaseException:
            report(*sys.exc_info())
        finally:
            if not mode or not success:
                a[2].set()
                b[2].set()
                w.close()

    finish_check = threading.Event()

    def offline_get(url, **kwargs):
        if not mode and "/repos/test/A/" in url:
            finish_check.wait(12)
            return response(github("v9.8.7"))
        return response(github("v1.0.0"))

    with (
        patch(
            "app.desktop.schedule_service.get_system_scheduler_backend",
            return_value=SimpleNamespace(
                supports_disabled=True, is_supported=True, list_all_entries=list
            ),
        ),
        patch("app.update.transport.requests.get", offline_get),
        # Mock the OS backend for the entire lifetime. Mocking only setup lets
        # keyboard.unhook_all() start native listeners during the exit check.
        patch("app.utils.hotkey_manager.keyboard", None),
        patch(
            "app.core.core.MaaFW",
            side_effect=[b[0], a[0]] if mode == "startup" else [a[0], b[0], fake_native()],
        ),
    ):
        from app.desktop.app_command_dispatcher import AppCommandDispatcher
        dispatcher = AppCommandDispatcher(loop)
        options, _, _ = parse_startup_cli({
            "startup": ["--config-id=A", "--direct-run"],
            "developer": ["--dev"],
        }.get(mode, []))
        w = create_window(loop, dispatcher, options)
        w.show()
        app.aboutToQuit.connect(loop.stop)
        with loop:
            loop.create_task(run())
            loop.run_forever()
            loop.run_until_complete(w.finish_shutdown())
            assert not w.service_coordinator.updates.active
            if mode:
                assert dispatcher.shutting_down
                assert not w.service_coordinator.get_running_config_ids()
                assert not w.pages.monitor.is_monitoring
                a[0].request_stop.assert_called_once()
                print("SAFE EXIT", mode, flush=True)
            loop.run_until_complete(dispatcher.close())
            remain = asyncio.all_tasks(loop)
            for task in remain:
                task.cancel()
            if remain:
                loop.run_until_complete(asyncio.gather(*remain, return_exceptions=True))
        from shiboken6 import isValid

        assert w.exit_flow is not None
        completed = w.exit_flow.completed
        pages = [w.pages.tasks, w.pages.schedule, w.pages.monitor, w.pages.home, w.pages.settings]
        if mode == "developer":
            pages.append(w.pages.test)
        if w.pages.bundles is not None:
            pages.append(w.pages.bundles)
        dispose_window(w)
        assert not any(isValid(obj) for obj in (w, *pages))
        print("GUI CLOSED", completed, len(errors), flush=True)
    faulthandler.cancel_dump_traceback_later()
    assert completed and success and not errors, errors
    assert "Submitting callback functools.partial" not in (
        root / "debug/gui.log"
    ).read_text(encoding="utf8")


if __name__ == "__main__":
    _exercise_window()
