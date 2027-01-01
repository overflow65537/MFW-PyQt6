"""Capture at log time without widgets, a real preview or a device."""

import asyncio
from contextlib import ExitStack
from dataclasses import FrozenInstanceError
from io import BytesIO
from threading import Event as Cancel
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

import pytest
from PIL import Image
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.core.item import TaskItem
from app.core.model import Event, RunMode
from app.desktop import runtime_logs
from app.desktop.log_archive import ArchiveRequest, LogZipOptions, package
from app.desktop.preflight import DesktopInputs, _task_labels
from app.desktop.runtime_context import RuntimeMonitorState
from app.desktop.runtime_logs import LogImages, RuntimeLogStore
from app.desktop.signals import ViewSignalBus
from app.presentation.monitor.controls import MonitorControls
from app.view.monitor import MonitorSession
from app.view.task_interface.task_interface_logic import TaskInterface


def frame(value=0, size=(16, 8)):
    return Image.new("RGB", size, (value,) * 3)


@pytest.fixture
def window():
    original = cfg.get(cfg.log_max_images)

    def set_window(size):
        cfg.set(cfg.log_max_images, size, save=False)

    try:
        set_window(25)
        yield set_window
    finally:
        set_window(original)


def test_preflight_replaces_labels_for_each_run(tmp_path):
    from core_case import write_case

    inputs = DesktopInputs()
    for key, label in (("A", "甲"), ("B", "乙"), ("A", "")):
        task = {"name": "Daily", "entry": "E", "label": label}
        repo = write_case(tmp_path, key, interface={"task": [task]})
        with ExitStack() as leases:
            inputs(repo, tmp_path, key, RunMode(), leases=leases)
        assert inputs.task_labels.get("T") == (label or "Daily")


def test_builtin_labels_use_translated_definition_even_when_names_collide():
    service = Mock()
    service.get_by_key.return_value = SimpleNamespace(label="$builtin")
    service.i18n_service.translate_text.return_value = "重名内置任务"
    inputs = SimpleNamespace(
        interface={
            "task": [
                {"name": "Daily", "label": "每日"},
                {"name": "Wait", "builtin_key": "wait", "label": "等待"},
            ]
        },
        builtins=service,
        config=SimpleNamespace(
            tasks=[
                TaskItem("Daily", "A", True, {}),
                TaskItem("Old name", "B", True, {}, "builtin", "wait"),
                TaskItem("Daily", "C", True, {}, "builtin", "daily"),
                TaskItem("Daily", "D", True, {}, "builtin", "daily"),
            ]
        ),
    )
    assert _task_labels(inputs) == {
        "A": "每日",
        "B": "等待",
        "C": "重名内置任务",
        "D": "重名内置任务",
    }
    service.get_by_key.assert_called_once_with("daily")
    service.i18n_service.translate_text.assert_called_once_with("$builtin")


def test_headless_snapshot_uses_own_task_and_frame_and_survives_switch(
    editor, tmp_path
):
    services, _, _ = editor
    a, b = (services.get_runtime_context(key) for key in "AB")
    # Invoke the export callback without ever constructing a task panel.
    task_page = Mock(spec=TaskInterface, service_coordinator=services)
    with patch.object(runtime_logs, "logger") as logger:
        for context, label, value in ((a, "Daily A", 10), (b, "Daily B", 80)):
            context.monitor.update_frame(frame(value))
            context.logs.append("INFO", "system")
            context.inputs.task_labels["T"] = label
            context.receive(
                Event("task_started", context.config_id, None, 1, "T", {"name": "raw"})
            )
            context.inputs.task_labels.clear()
            context.events.log_output.emit("DEBUG", "**raw text**")
            system, row = context.logs.entries[-2:]
            assert system.image_bytes is system.task_name is None
            assert (row.level, row.text, row.task_id, row.task_name) == (
                "DEBUG",
                "**raw text**",
                "T",
                label,
            )
            assert Image.open(BytesIO(row.image_bytes)).getpixel((0, 0)) == (value,) * 3
            with pytest.raises(FrozenInstanceError):
                row.image_bytes = None
        logger.info.assert_not_called()

    # The first and third rows have no image but still occupy their indices.
    a.current_task = None
    a.logs.append("INFO", "between")
    a.receive(Event("task_started", "A", None, 2, "T", {"name": "event fallback"}))
    a.logs.append("INFO", "same image")
    assert a.logs.entries[-1].task_name == "event fallback"
    images = TaskInterface.snapshot_log_images(task_page)
    assert [image.index for image in images] == [1, 3]
    assert images[0].pixels is images[1].pixels
    assert images[0].timestamp == a.logs.entries[1].timestamp
    request = ArchiveRequest(LogZipOptions(), "Resource", "v1", images)
    assert services.select_config("B")
    a.logs.clear()
    assert TaskInterface.snapshot_log_images(task_page)[0].task_name == "Daily B"

    root = tmp_path / "archive"
    (root / "debug").mkdir(parents=True)
    result = package(root, request, Cancel(), Mock())
    stamp = images[0].timestamp.replace(":", "_")
    stamp3 = images[1].timestamp.replace(":", "_")
    names = [f"live/0001_Daily_A_{stamp}.png", f"live/0003_event_fallback_{stamp3}.png"]
    assert images[0].task_id == images[1].task_id == "T"
    assert result.path is not None
    with ZipFile(result.path) as archive:
        assert archive.namelist() == names
        for name, image in zip(names, images, strict=True):
            assert archive.read(name) == image.pixels


def test_same_frame_is_copied_sampled_and_encoded_once(window):
    state = RuntimeMonitorState()
    logs = RuntimeLogStore(task_id_provider=lambda: "T", images=state.log_images)
    source = frame(15)
    with (
        patch.object(source, "copy", wraps=source.copy) as copy,
        patch.object(
            runtime_logs, "_encode_png", wraps=runtime_logs._encode_png
        ) as encode,
        patch.object(runtime_logs, "logger") as logger,
        patch.object(cfg, "get", wraps=cfg.get) as get,
    ):
        state.update_frame(source)
        source.putpixel((0, 0), (255,) * 3)
        stored = state._latest_frame
        assert stored is not None
        with patch.object(stored, "resize", wraps=stored.resize) as sample:
            for i in range(1000):
                logs.append("INFO", str(i))
            sample.assert_called_once()
        copy.assert_called_once()
        encode.assert_called_once()
        assert get.call_count <= 1
        logger.info.assert_not_called()
        assert len(logs.entries) == 500
        assert logs.entries[0].text == "500"
        assert all(row.image_bytes is None for row in logs.entries[:-25])
        images = logs.snapshot_images()
        assert len(images) == 25
        assert all(image.pixels is images[0].pixels for image in images)
        assert isinstance(images[0].pixels, bytes)
        assert Image.open(BytesIO(images[0].pixels)).getpixel((0, 0)) == (15,) * 3
        logs.clear()
        assert not logs.entries and not logs.snapshot_images()
        logs.append("INFO", "new")
        assert encode.call_count == 2


def test_similarity_compares_to_the_last_encoded_image_and_checks_geometry():
    images = LogImages()
    with patch.object(
        runtime_logs, "_encode_png", wraps=runtime_logs._encode_png
    ) as encode:
        images.update(frame(10))
        first = images.capture()
        assert isinstance(first, bytes)
        assert Image.open(BytesIO(first)).size == (16, 8)
        images.update(frame(12))
        assert images.capture() is first
        images.update(frame(13))
        assert images.capture() != first
        for size, expected in (((1800, 900), (1440, 720)), ((900, 1800), (720, 1440))):
            images.update(frame(13, size))
            captured = images.capture()
            assert isinstance(captured, bytes)
            assert Image.open(BytesIO(captured)).size == expected
        assert encode.call_count == 4


def test_connection_changes_and_broken_frames_never_reuse_old_png():
    connection = "old"
    state = RuntimeMonitorState(connection=lambda: connection)
    images = state.log_images
    state.update_frame(frame(), connection_id="old")
    assert images.capture()
    connection = "new"
    assert images.capture() is None
    state.update_frame(frame(), connection_id="old")
    assert images.capture() is None
    state.update_frame(frame())
    assert images.capture()
    damaged = frame()
    damaged.close()
    state.update_frame(damaged)
    assert images.capture() is None
    latest = state.latest_frame
    assert latest is not None and latest.size == (16, 8)
    state.update_frame(frame(size=(0, 8)))
    assert images.capture() is None
    state.update_frame(frame())
    with patch.object(runtime_logs, "_encode_png", side_effect=OSError):
        assert images.capture() is None
    state.update_frame(frame().convert("RGBA"))
    assert images.capture()
    state.clear_frame()
    assert images.capture() is None


def test_detaching_preview_keeps_only_ui_replay(editor):
    state = RuntimeMonitorState()
    runtime = SimpleNamespace(monitor=state, preview=Mock())
    signals = ViewSignalBus()
    controls = MonitorControls(runtime, signals, MonitorSession, auto=False)
    controls.bind()
    try:
        state.update_frame(frame(10))
        assert state.log_images.capture()
        runtime.monitor = RuntimeMonitorState()
        signals.active_runtime_changed.emit("B")
        latest = state.latest_frame
        assert latest is not None and latest.getpixel((0, 0)) == (10,) * 3
        assert state.log_images.capture() is None
        runtime.monitor = state
        signals.active_runtime_changed.emit("A")
        assert state.log_images.capture() is None
        state.update_frame(frame(20))
        assert state.log_images.capture()
        assert controls.current is not None
        controls.current.stop()
        assert state.log_images.capture() is None
    finally:
        controls.shutdown()


def test_resize_discards_only_expired_images_and_honors_explicit_text_limit(window):
    images = LogImages()
    images.update(frame())
    logs = RuntimeLogStore(task_id_provider=lambda: "T", images=images)
    with patch.object(runtime_logs, "logger"):
        window(540)
        for index in range(550):
            logs.append("INFO", str(index))
        assert len(logs.entries) == len(logs.snapshot_images()) == 540
        previous = logs.snapshot_images()
        window(2)
        assert len(logs.entries) == 500
        assert all(row.image_bytes is None for row in logs.entries[:-2])
        assert [image.index for image in logs.snapshot_images()] == [0, 1]
        window(4)
        images.update(frame(55))
        assert [image.index for image in logs.snapshot_images()] == [2, 3]
        assert previous[0].pixels is logs.entries[-1].image_bytes
        bounded = RuntimeLogStore(max_entries=2)
        for index in range(4):
            bounded.append("INFO", str(index))
        assert [row.text for row in bounded.entries] == ["2", "3"]
        bounded.set_max_entries(1)
        assert len(bounded.entries) == bounded.visible_limit == 1


def test_shutdown_releases_frames_and_disconnects_resizing(editor, window):
    context = editor[0].get_runtime_context("A")
    logs = context.logs
    context.current_task = "T"
    context.monitor.update_frame(frame())
    logs.append("INFO", "active")
    snapshot = logs.snapshot_images()
    asyncio.run(context.close())
    assert context.monitor.latest_frame is None
    assert context.monitor.log_images.capture() is None
    assert not logs.entries
    window(1)
    assert logs.visible_limit == 25
    logs.append("INFO", "late")
    assert not logs.entries
    assert Image.open(BytesIO(snapshot[0].pixels)).size == (16, 8)


async def wait_until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(0.005)


def test_bounded_encoder_retries_only_for_future_rows_and_keeps_export_snapshots(
    editor, tmp_path
):
    services, _, _ = editor
    a, b = (services.get_runtime_context(key) for key in "AB")
    a.current_task = b.current_task = "T"
    a.current_task_name, b.current_task_name = "Run A", "Run B"
    main_thread = get_ident()
    release, started = Cancel(), Cancel()
    calls = []
    encode = runtime_logs._encode_png

    def slow(image):
        assert get_ident() != main_thread
        calls.append(image.getpixel((0, 0)))
        started.set()
        assert release.wait(3)
        return encode(image)

    async def exercise():
        try:
            a.monitor.update_frame(frame(10))
            for i in range(10):
                a.logs.append("INFO", f"line {i}")
            await wait_until(started.is_set)
            assert len(a.logs.entries) == 10
            assert all(row.image_bytes is None for row in a.logs.entries)
            snapshot = a.logs.snapshot_images()
            assert len(snapshot) == 10
            assert all(item.pixels is snapshot[0].pixels for item in snapshot)
            assert not snapshot[0].pixels.done()
            root = tmp_path / "during-capture"
            (root / "debug").mkdir(parents=True)
            request = ArchiveRequest(LogZipOptions(), "Run", "v1", snapshot)
            archive = asyncio.create_task(
                asyncio.to_thread(package, root, request, Cancel(), Mock())
            )
            await asyncio.sleep(0)
            assert not archive.done()
            a.logs.clear()
            a.monitor.update_frame(frame(100))
            b.monitor.update_frame(frame(40))
            b.logs.append("INFO", "queued")
            b_snapshot = b.logs.snapshot_images()
            assert not b_snapshot[0].pixels.done()
            services._instances.discard("B")
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            a.logs.append("INFO", "queue full")
            assert a.logs.entries[-1].text == "queue full"
            assert not a.logs.snapshot_images()
        finally:
            release.set()
        await wait_until(lambda: not services._instances.log_encoder._pending)
        assert not a.logs.snapshot_images()
        assert calls == [(10,) * 3, (40,) * 3]
        assert (
            Image.open(BytesIO(b_snapshot[0].resolve(Cancel()))).getpixel((0, 0))
            == (40,) * 3
        )
        result = await archive
        assert result.path is not None
        with ZipFile(result.path) as data:
            files = data.namelist()
            assert files and all("Run_A" in name for name in files)
            assert all(
                Image.open(BytesIO(data.read(name))).getpixel((0, 0)) == (10,) * 3
                for name in files
            )
        a.logs.append("INFO", "retry")
        await wait_until(lambda: a.logs.entries[-1].image_bytes)
        assert not a.logs.entries[0].image_bytes
        assert [image.index for image in a.logs.snapshot_images()] == [1]
        assert calls[-1] == (100,) * 3

    with patch.object(runtime_logs, "_encode_png", side_effect=slow):
        asyncio.run(exercise())


def test_worker_exception_releases_slot_and_omits_failed_image(editor):
    context = editor[0].get_runtime_context("A")
    context.current_task = "T"

    async def exercise():
        loop = asyncio.get_running_loop()
        errors = Mock()
        loop.set_exception_handler(errors)
        context.monitor.update_frame(frame(10))
        with patch.object(runtime_logs, "_encode_png", side_effect=LookupError):
            context.logs.append("INFO", "failed")
            saved = context.logs.snapshot_images()
            await wait_until(lambda: context.logs.entries[0].pending_image is None)
            assert saved[0].resolve(Cancel()) is None
        assert not context.logs.snapshot_images()
        context.monitor.update_frame(frame(20))
        context.logs.append("INFO", "working")
        await wait_until(lambda: context.logs.entries[-1].image_bytes)
        assert len(context.logs.snapshot_images()) == 1
        errors.assert_not_called()

    asyncio.run(exercise())


def test_extreme_frame_and_single_over_budget_png_are_ignored(monkeypatch):
    images = LogImages()
    images.update(frame(10))
    assert images.capture()
    images.update(frame(size=(runtime_logs.MAX_FRAME_EDGE + 1, 1)))
    assert images.capture() is None
    monkeypatch.setattr(runtime_logs, "MAX_FRAME_PIXELS", 16)
    images.update(frame(size=(5, 4)))
    assert images.capture() is None
    monkeypatch.setattr(runtime_logs, "MAX_LOG_IMAGE_BYTES", 2)
    images.update(frame(size=(4, 4)))
    assert images.capture() is None


def test_text_only_window_drops_last_cached_png(window):
    window(1)
    task = "T"
    images = LogImages()
    logs = RuntimeLogStore(task_id_provider=lambda: task, images=images)
    images.update(frame())
    with patch.object(
        runtime_logs, "_encode_png", wraps=runtime_logs._encode_png
    ) as encode:
        logs.append("INFO", "with image")
        task = None
        logs.append("INFO", "system")
        assert not logs.snapshot_images()
        task = "T"
        logs.append("INFO", "with image again")
        assert encode.call_count == 2
    logs.close()
    assert images.capture() is None
