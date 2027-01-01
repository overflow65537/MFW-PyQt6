"""Migrate real temporary resources. Interrupt between individual durable steps."""

import asyncio
from pathlib import Path
from unittest.mock import Mock, PropertyMock, patch

import pytest
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.core.config.locks import bundle_lock
from app.desktop.contracts import UpdateSource
from app.desktop.coordinator import ServiceCoordinator
from app.desktop.resource_migration import RecoveryRequired, ResourceMigration


class PowerLoss(BaseException):
    """Skip normal exception handlers to simulate termination."""


@pytest.fixture
def mode(editor, monkeypatch):
    enabled = []
    read = cfg.get
    monkeypatch.setattr(
        cfg,
        "get",
        lambda item: (
            bool(enabled) if item is cfg.multi_resource_adaptation else read(item)
        ),
    )

    def save(item, value, save=True):
        assert item is cfg.multi_resource_adaptation
        if value:
            enabled.append(value)
        else:
            enabled.clear()

    monkeypatch.setattr(cfg, "set", save)
    return enabled


@pytest.fixture
def embedded(editor, mode, tmp_path):
    c, repo, events = editor
    source = tmp_path / "bundle A"
    for child in source.iterdir():
        child.rename(tmp_path / child.name)
    source.rmdir()
    (tmp_path / "res/item").write_text("data")
    assert c._config_service.update_bundle("A", "./")
    c._refresh_current_editor()
    QApplication.processEvents()
    events.clear()
    return c, repo, tmp_path / "bundle/project A"


def test_complete_once_and_preserve_others(embedded, mode, tmp_path):
    c, repo, target = embedded
    published = []
    c.view_signals.resources_enabled.connect(
        lambda: published.append((c.interface_path, mode.copy()))
    )
    (tmp_path / "unrelated.txt").write_text("local")
    assert c.enable_multi_resource()
    assert not c.migration.embedded
    assert published == [(target / "interface.json", [True])]
    assert (target / "res/item").read_text() == "data"
    assert (tmp_path / "unrelated.txt").read_text() == "local"
    assert not c.migration.work.exists()
    paths = repo.load_main_config()["bundle"]
    assert paths["A"]["path"] == paths["project A"]["path"] == "./bundle/project A"
    assert paths["B"]["path"] == "bundle B"
    assert c.configs.get_current_bundle() == paths["A"]
    assert not c.enable_multi_resource()
    with patch.object(c.migration, "run", side_effect=AssertionError):
        c.restore_multi_resource()
    assert mode == [True]
    assert len(published) == 1


def test_independent_bundles_need_no_file_move(editor, mode):
    c, repo, _ = editor
    original = repo.load_main_config()
    with bundle_lock(Path(c.interface_path).parent):
        assert not c.enable_multi_resource()
        assert not mode
    assert c.enable_multi_resource()
    assert repo.load_main_config() == original
    assert not c.migration.work.exists()
    assert mode == [True]


def test_legacy_enabled_without_manifest_is_completed_once(embedded, mode):
    c, _, target = embedded
    mode.append(True)
    c.restore_multi_resource()
    c.restore_multi_resource()
    assert c.interface_path == target / "interface.json"
    assert mode == [True]


def test_mixed_distribution_folder_jsonc_and_indexed_sibling(embedded, mode, tmp_path):
    c, repo, target = embedded
    (tmp_path / "interface.json").rename(tmp_path / "interface.jsonc")
    (tmp_path / "res/program.dat").write_text("protected")
    (tmp_path / "file_list.txt").write_text("./res/program.dat\n./file_list.txt\n")
    (tmp_path / "update").mkdir()
    (tmp_path / "update/archive.zip").write_bytes(b"keep")
    assert c.enable_multi_resource()
    assert c.interface_path == target / "interface.jsonc"
    assert (target / "res/item").read_text() == "data"
    assert (tmp_path / "res/program.dat").read_text() == "protected"
    assert (tmp_path / "bundle B/interface.json").is_file()
    assert (tmp_path / "update/archive.zip").read_bytes() == b"keep"
    assert repo.load_main_config()["bundle"]["B"]["path"] == "bundle B"


@pytest.mark.parametrize(
    "who", ["background", "preview", "pending", "cli", "target", "conflict"]
)
def test_reject_before_any_move(embedded, mode, tmp_path, who):
    c, repo, target = embedded
    original = repo.main_config_path.read_bytes()
    if who == "conflict":
        target.mkdir(parents=True)
        (target / "old").write_text("keep")
    if who == "pending":
        c.updates.hold_restart("pending")
    with (
        patch.object(
            c._instances, "running", return_value=["B"] if who == "background" else []
        ),
        patch.object(
            type(c.get_runtime_context()),
            "monitoring",
            new_callable=PropertyMock,
            return_value=who == "preview",
        ),
        bundle_lock({"cli": tmp_path, "target": target}.get(who, tmp_path / "other")),
    ):
        assert not c.enable_multi_resource()
    assert not mode
    assert repo.main_config_path.read_bytes() == original
    assert (tmp_path / "res/item").read_text() == "data"
    assert not c.migration.work.exists()
    if who == "conflict":
        assert (target / "old").read_text() == "keep"


@pytest.mark.parametrize("when", ["prepared", "staging", "moved", "indexed", "ready"])
def test_midflight_failure_rejects_run_and_rolls_back(embedded, mode, tmp_path, when):
    c, repo, target = embedded
    before = repo.load_main_config()
    save = c.migration._save
    rejected = []

    def fail(record, phase):
        save(record, phase)
        if phase == when:
            rejected.append(asyncio.run(c._instances.start_result("B")).reason)
            assert c.updates.application(UpdateSource.MANUAL) is None
            raise OSError("disk failure")

    with patch.object(c.migration, "_save", side_effect=fail):
        assert not c.enable_multi_resource()
    assert rejected == ["migrating"]
    assert not mode
    assert not target.exists()
    assert not c.migration.journal.exists()
    assert repo.load_main_config() == before
    assert (tmp_path / "res/item").read_text() == "data"
    assert c.interface_path == tmp_path / "interface.json"
    assert c.configs.get_current_bundle()["path"] == "./"
    assert c.runtime.can_change_modes()
    assert not c.updates.migrating


@pytest.mark.parametrize(
    "when", ["prepared", "staging", "moved", "indexed", "ready", "enabled"]
)
def test_startup_recovers_before_interface_discovery(embedded, mode, tmp_path, when):
    c, repo, target = embedded
    before = repo.load_main_config()
    save = c.migration._save

    def interrupt(record, phase):
        save(record, phase)
        if phase == when:
            raise PowerLoss

    clear = c.migration._clear if when != "enabled" else Mock(side_effect=PowerLoss)
    with (
        patch.object(c.migration, "_save", side_effect=interrupt),
        patch.object(c.migration, "_clear", clear),
        pytest.raises(PowerLoss),
    ):
        c.enable_multi_resource()
    assert c.migration.journal.is_file()
    fresh = ServiceCoordinator(repo.main_config_path)
    try:
        fresh.restore_multi_resource()
        assert not c.migration.journal.exists()
        if when == "enabled":
            assert mode == [True]
            assert fresh.interface_path == target / "interface.json"
            assert not (tmp_path / "interface.json").exists()
        else:
            assert repo.load_main_config() == before
            assert not target.exists()
            assert not mode
            assert fresh.interface_path == tmp_path / "interface.json"
        assert fresh.interface_path is not None
        assert (Path(fresh.interface_path).parent / "res/item").read_text() == "data"
        assert fresh.tasks.interface["name"] == "project A"
    finally:
        asyncio.run(fresh.close())


def test_incomplete_rollback_preserves_both_copies_and_blocks_commands(
    embedded, mode, tmp_path
):
    c, repo, target = embedded
    save = c.migration._save
    replacement = tmp_path / "interface.json"
    messages = []

    def capture(level, message):
        messages.append((level, message))

    def fail(record, phase):
        save(record, phase)
        if phase == "moved":
            replacement.write_text("conflict")
            raise OSError("conflict")

    signalBus.info_bar_requested.connect(capture)
    try:
        with patch.object(c.migration, "_save", side_effect=fail):
            assert not c.enable_multi_resource()
    finally:
        signalBus.info_bar_requested.disconnect(capture)
    assert any(
        level == "error" and str(c.migration.journal) in msg for level, msg in messages
    )
    assert not mode
    assert replacement.read_text() == "conflict"
    assert not asyncio.run(c.run_configuration("A"))
    assert not c.runtime.can_change_modes()
    assert c.updates.closing
    with pytest.raises(RecoveryRequired):
        ResourceMigration(repo).recover(False)
    assert (target / "interface.json").is_file()
    assert c.migration.journal.is_file()
    replacement.unlink()
    ResourceMigration(repo).recover(False)
    assert "project A" in replacement.read_text()
    assert not c.migration.journal.exists()


@pytest.mark.parametrize("fail_at", ["index", "parse", "preferences"])
def test_write_and_parse_errors_leave_previous_editor(
    embedded, mode, tmp_path, fail_at
):
    c, repo, target = embedded
    before = repo.load_main_config()
    target.mkdir(parents=True)
    write = c.migration.repo._save_json

    def write_index(path, record):
        if path == repo.main_config_path:
            raise PermissionError("index")
        return write(path, record)

    def preferences(item, value, save=True):
        if save:
            mode.append(value)
            raise PermissionError("prefs")
        mode.clear()

    hooks = {
        "index": patch.object(c.migration.repo, "_save_json", side_effect=write_index),
        "parse": patch(
            "app.desktop.coordinator.InterfaceManager.create_isolated",
            side_effect=ValueError("parse"),
        ),
        "preferences": patch.object(cfg, "set", side_effect=preferences),
    }
    with hooks[fail_at]:
        assert not c.enable_multi_resource()
    assert not mode
    assert target.is_dir() and not list(target.iterdir())
    assert c.interface_path == tmp_path / "interface.json"
    assert repo.load_main_config() == before
    assert (tmp_path / "res/item").read_text() == "data"
    assert c.runtime.can_change_modes()
