"""Desktop-only fixtures import Qt on demand so the headless suite stays independent."""

import asyncio
from unittest.mock import patch

import pytest


@pytest.fixture
def editor(tmp_path, monkeypatch):
    from core_case import fake_native, write_case
    from PySide6.QtWidgets import QApplication

    from app.desktop.coordinator import ServiceCoordinator
    from app.desktop.system_scheduler import NoopSystemSchedulerBackend

    monkeypatch.chdir(tmp_path)
    app = QApplication.instance() or QApplication([])
    write_case(tmp_path, "A")
    repo = write_case(tmp_path, "B")
    index = repo.load_main_config()
    index["curr_config_id"] = "A"
    repo.save_main_config(index)
    with (
        patch(
            "app.desktop.schedule_service.get_system_scheduler_backend",
            NoopSystemSchedulerBackend,
        ),
        patch("app.core.core.MaaFW", side_effect=lambda *a, **k: fake_native()),
    ):
        c = ServiceCoordinator(repo.main_config_path)
        assert c.options.select_task(c.tasks.target, "T")
        app.processEvents()
        signals = []
        c.view_signals.config_changed.connect(signals.append)
        try:
            yield c, repo, signals
        finally:
            asyncio.run(c.close())
            app.processEvents()
