import asyncio
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from app.desktop.archive_service import ArchiveService
from app.desktop.log_archive import (
    ArchiveCancelled,
    ArchiveRequest,
    LiveImage,
    LogZipOptions,
    clean_debug_files,
    package,
    preview,
)
from app.view.main_window.archive import ArchiveDialogController


@pytest.fixture
def request_data(tmp_path):
    for name in (
        "maafw.log",
        "maafw.bak.234.log.gz",
        "gui.log.1",
        "clash.log",
        "other.txt",
        "agent.bin",
        "manual.zip",
        "vision/one.bmp",
        "screenshot/two.jpg",
        "on_error/three.webp",
        "save_screen/four.png",
    ):
        item = tmp_path / "debug" / name
        item.parent.mkdir(exist_ok=True, parents=True)
        item.write_bytes(name.encode())
    return ArchiveRequest(
        LogZipOptions(),
        "猫/项目",
        "v1",
        (
            LiveImage(1, "00:00:01", "T/One", b"snapshot"),
            LiveImage(3, "00:00:02", "T", b"snapshot"),
        ),
    )


def test_real_zip_with_live_snapshot_and_categories(tmp_path, request_data):
    progress = Mock()
    result = package(tmp_path, request_data, Event(), progress)
    assert result.path is not None
    assert result.path.name.startswith("猫_项目-v1-")
    with ZipFile(result.path) as archive:
        assert archive.read("live/0001_T_One_00_00_01.png") == b"snapshot"
        assert archive.read("live/0003_T_00_00_02.png") == b"snapshot"
        assert archive.read("maafw.bak.234.log.gz") == b"maafw.bak.234.log.gz"
        assert "manual.zip" not in archive.namelist()
        assert len(archive.infolist()) == 12
        sizes = preview(tmp_path, request_data, Event())
        assert sum(item.file_size for item in archive.infolist()) == sizes.total_size
        assert sizes.live_images_size == 2 * len(b"snapshot")
    progress.assert_called_with(12, 12, "")


def test_only_merge_adjacent_frames_with_matching_attribution(tmp_path, request_data):
    row = LiveImage(1, "00:00:01", "Daily", b"shared", task_id="A")
    images = (
        row,
        replace(row, index=2),
        replace(row, index=3, task_id="B"),
        replace(row, index=4, task_name="Other"),
        replace(row, index=6, task_name="Other"),
        replace(row, index=7, task_name="Other", timestamp="00:00:02"),
        replace(row, index=8, task_name="Other", timestamp="00:00:02", pixels=b"new"),
    )
    request = replace(request_data, images=images)
    result = package(tmp_path, request, Event(), Mock())
    assert result.path is not None
    with ZipFile(result.path) as archive:
        assert [name for name in archive.namelist() if name.startswith("live/")] == [
            "live/0001_[0001-0002]_Daily_00_00_01.png",
            "live/0003_Daily_00_00_01.png",
            "live/0004_Other_00_00_01.png",
            "live/0006_Other_00_00_01.png",
            "live/0007_Other_00_00_02.png",
            "live/0008_Other_00_00_02.png",
        ]
        assert archive.read("live/0008_Other_00_00_02.png") == b"new"
    assert (
        preview(tmp_path, request, Event()).live_images_size == 5 * len(b"shared") + 3
    )


def test_archive_resolves_pending_images_and_skips_failed_frames(
    tmp_path, request_data
):
    good, failed, cancelled, empty = (Future() for _ in range(4))
    failed.set_exception(OSError("bad frame"))
    cancelled.cancel()
    empty.set_result(None)
    request = replace(
        request_data,
        images=tuple(
            LiveImage(i, "00:00:01", "Task", pixels)
            for i, pixels in enumerate((good, failed, cancelled, empty, good))
        ),
    )
    with ThreadPoolExecutor(1) as pool:
        work = pool.submit(package, tmp_path, request, Event(), Mock())
        good.set_result(b"finished")
        result = work.result(timeout=5)
    assert result.path is not None
    with ZipFile(result.path) as archive:
        entries = [name for name in archive.namelist() if name.startswith("live/")]
        assert entries == ["live/0000_Task_00_00_01.png", "live/0004_Task_00_00_01.png"]
        assert all(archive.read(name) == b"finished" for name in entries)
    assert preview(tmp_path, request, Event()).live_images_size == 2 * len(b"finished")


def test_cancelling_a_preview_leaves_its_image_available_for_export(
    tmp_path, request_data
):
    waiting = Event()

    class Pending(Future):
        def done(self):
            waiting.set()
            return super().done()

    pending = Pending()
    image = replace(request_data.images[0], pixels=pending)
    request = replace(request_data, images=(image,))
    cancel = Event()
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(preview, tmp_path, request, cancel)
        try:
            assert waiting.wait(3)
            cancel.set()
            with pytest.raises(ArchiveCancelled):
                task.result(timeout=2)
        finally:
            pending.set_result(b"late image")
    result = package(tmp_path, request, Event(), Mock())
    assert result.path is not None
    with ZipFile(result.path) as archive:
        assert archive.read("live/0001_T_One_00_00_01.png") == b"late image"


def test_other_files_do_not_reintroduce_unchecked_or_expired_categories(
    tmp_path, request_data
):
    os.utime(tmp_path / "debug/vision/one.bmp", (1, 1))
    os.utime(tmp_path / "debug/gui.log.1", (1, 1))
    options = LogZipOptions(
        include_maafw_logs=False,
        include_other_text_logs=False,
        include_screenshot_images=False,
        include_other_images=False,
        include_live_images=False,
        gui_logs_time_range=timedelta(hours=1),
        vision_time_range=timedelta(days=1),
    )
    result = package(tmp_path, replace(request_data, options=options), Event(), Mock())
    assert result.path is not None
    with ZipFile(result.path) as archive:
        assert archive.namelist() == ["agent.bin", "on_error/three.webp"]


def test_log_tail_only_for_uncompressed_active_files_and_skip_unreadable(
    tmp_path, request_data, monkeypatch
):
    monkeypatch.setattr("app.desktop.log_archive._TAIL_BYTES", 6)
    (tmp_path / "debug/maafw.log").write_bytes(b"prefix\nlast")
    read = Path.open

    def locked(path, *args, **kwargs):
        if path.name == "clash.log":
            raise PermissionError("locked")
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", locked)
    result = package(tmp_path, request_data, Event(), Mock())
    assert result.skipped == ("clash.log (locked)",)
    assert result.path is not None
    with ZipFile(result.path) as archive:
        assert archive.read("maafw.log") == b"last"
        assert archive.read("maafw.bak.234.log.gz") == b"maafw.bak.234.log.gz"


def test_cancel_and_failure_keep_previous_and_unrelated_archives(
    tmp_path, request_data
):
    original = package(tmp_path, request_data, Event(), Mock()).path
    assert original is not None
    unrelated = original.with_name("other.zip")
    with ZipFile(unrelated, "w") as archive:
        archive.writestr("user", "data")
    cancel = Event()
    with pytest.raises(ArchiveCancelled):
        package(tmp_path, request_data, cancel, lambda *_: cancel.set())
    with (
        patch("app.desktop.log_archive._write_entry", side_effect=OSError("full")),
        pytest.raises(OSError),
    ):
        package(tmp_path, request_data, Event(), Mock())
    assert set(original.parent.iterdir()) == {original, unrelated}
    latest = package(tmp_path, request_data, Event(), Mock()).path
    assert latest is not None
    assert set(original.parent.iterdir()) == {latest, unrelated}


def test_cleanup_preserves_user_screenshots(tmp_path, request_data):
    saved = tmp_path / "debug/save_screen/four.png"
    old = tmp_path / "debug/on_error/three.webp"
    for f in (old, saved):
        os.utime(f, (1, 1))
    clean_debug_files(tmp_path, True)
    assert saved.exists() and not old.exists()


def test_missing_debug_or_no_files(tmp_path):
    req = ArchiveRequest(LogZipOptions(), "A", "v")
    assert package(tmp_path, req, Event(), Mock()).reason == "missing"
    (tmp_path / "debug").mkdir()
    assert package(tmp_path, req, Event(), Mock()).reason == "empty"


def test_dialog_snapshots_only_on_gui_thread_and_reports_on_gui(tmp_path, request_data):
    app = QApplication.instance() or QApplication([])
    thread = threading.get_ident()
    window = QWidget()
    service = ArchiveService(tmp_path, window)
    contexts = []

    def snapshot():
        contexts.append(threading.get_ident())
        return request_data.images

    api = SimpleNamespace(data={"name": "A", "version": "v1"})
    controller = ArchiveDialogController(window, service, api, snapshot)
    loop = QEventLoop()
    service.finished.connect(lambda _: loop.quit())
    watchdog = QTimer()
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(loop.quit)
    watchdog.start(5000)
    try:
        controller.show()
        original = controller.dialog
        controller.show()
        assert controller.dialog is original
        controller.preview(1, request_data.options)
        with patch("app.view.main_window.archive.QDesktopServices.openUrl") as open_dir:
            controller.start(request_data.options)
            assert not service.start(request_data)
            api.data["name"] = "B"
            loop.exec()
            assert not service.running
            open_dir.assert_called_once()
        assert contexts == [thread, thread]
        assert (tmp_path / "report").is_dir()
        assert len(list((tmp_path / "report").glob("A-*.zip"))) == 1
    finally:
        watchdog.stop()
        controller.shutdown()
        asyncio.run(service.close())
        window.deleteLater()
        app.processEvents()


def test_close_waits_for_worker_after_cancel(tmp_path, request_data):
    app = QApplication.instance() or QApplication([])
    service = ArchiveService(tmp_path)
    entered, release = Event(), Event()

    def delayed(root, request, cancel, progress):
        entered.set()
        release.wait(2)
        assert cancel.is_set()
        return package(root, request, cancel, progress)

    async def exercise():
        with patch("app.desktop.archive_service.package", delayed):
            assert service.start(request_data)
            assert entered.wait(2)
            closing = asyncio.create_task(service.close())
            await asyncio.sleep(0)
            assert not closing.done()
            assert not service.start(request_data)
            release.set()
            await asyncio.wait_for(closing, 3)
            assert not service.running

    asyncio.run(exercise())
    app.processEvents()
    assert not (tmp_path / "report").exists()
