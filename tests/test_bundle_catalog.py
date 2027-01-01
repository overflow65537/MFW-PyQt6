"""Bundle operations use real indexes, isolated Interface previews and cooperative locks."""

import asyncio
import json
import threading
from unittest.mock import patch

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication

from app.common.config import cfg
from app.core.config.locks import ConfigBusy, bundle_lock
from app.desktop.bundles import BundleError, repair_paths


@pytest.fixture
def catalog(editor, monkeypatch):
    c = editor[0]
    read = cfg.get
    monkeypatch.setattr(
        cfg,
        "get",
        lambda key: True if key is cfg.multi_resource_adaptation else read(key),
    )
    return c.bundles


def incoming(tmp_path, name="Example", folder="source"):
    path = tmp_path / folder
    path.mkdir(parents=True)
    (path / "asset").write_text("sample")
    interface = path / "interface.jsonc"
    interface.write_text(
        "// sample\n"
        + json.dumps(
            {
                "name": name,
                "license": "license content",
                "welcome": "welcome content",
                "version": "v3",
                "resource": [],
                "controller": [],
                "task": [],
            }
        )
    )
    return interface


def submit(catalog, file, name=""):
    messages = []

    async def run():
        token = catalog.submit_import(file, name)
        await catalog.wait_idle()
        assert len(messages) == 1 and messages[0][0] == token
        return messages[0][1:]

    catalog.import_finished.connect(lambda *args: messages.append(args))
    return asyncio.run(run())


@pytest.mark.parametrize("same", [True, False])
def test_import_preserves_source_and_existing_destination(
    catalog, tmp_path, editor, same
):
    c, repo, _ = editor
    target = tmp_path / "bundle/Example"
    file = incoming(tmp_path, folder="bundle/Example" if same else "elsewhere")
    assert submit(catalog, file, "My display name") == ("Example", "")
    assert file.is_file() and (file.parent / "asset").read_text() == "sample"
    assert (target / "asset").read_text() == "sample"
    assert repo.load_main_config()["bundle"]["Example"] == {
        "name": "My display name",
        "path": "./bundle/Example",
    }
    assert c.configs.current_config_id == "A"
    assert c.tasks.interface["name"] == "project A"
    info = catalog.get("Example")
    assert info.title == "My display name"
    assert info.interface["license"] == "license content"
    assert info.interface["welcome"] == "welcome content"
    assert submit(catalog, file)[1]
    assert (target / "asset").read_text() == "sample"


@pytest.mark.parametrize(
    "failure", ["target", "index", "malformed", "invalid", "cli", "same_name", "nested"]
)
def test_refuse_or_restore_without_overwrite(catalog, tmp_path, editor, failure):
    c, repo, _ = editor
    before = repo.main_config_path.read_bytes()
    file = incoming(
        tmp_path,
        name={"invalid": "../outside", "same_name": "A"}.get(failure, "Example"),
    )
    target = tmp_path / "bundle/Example"
    if failure == "malformed":
        file.write_text("{")
    if failure == "target":
        target.mkdir(parents=True)
        (target / "keep").write_text("original")
    if failure == "nested":
        file = file.rename(tmp_path / file.name)
    with (
        bundle_lock(file.parent if failure == "cli" else tmp_path / "other"),
        patch.object(
            c._config_repo,
            "save_main_config",
            return_value=failure != "index",
        ) as save,
    ):
        assert submit(catalog, file)[1]
        assert save.call_count == int(failure == "index")
    assert repo.main_config_path.read_bytes() == before
    assert file.is_file()
    if failure == "target":
        assert (target / "keep").read_text() == "original"
    else:
        assert not target.exists()
    assert not list((tmp_path / "bundle").glob(".import-*"))


def test_missing_resource_never_borrows_another_configuration(editor, tmp_path):
    c, repo, events = editor
    old = repo.main_config_path.read_bytes()
    (tmp_path / "bundle B/interface.json").unlink()
    assert not c.select_config("B")
    QApplication.processEvents()
    assert events == []
    assert c.runtime.config_id == "A"
    assert repo.main_config_path.read_bytes() == old
    assert c.bundles.get("B").interface == {}
    assert all(name != "B" for name, *_ in c.bundles.entries())


def test_repair_matches_unique_identity_and_keeps_ambiguous_entries(editor, tmp_path):
    _, repo, _ = editor
    (tmp_path / "bundle B/interface.json").unlink()
    incoming(tmp_path, "Unrelated", "bundle/other")
    repair_paths(repo)
    assert repo.load_main_config()["bundle"]["B"]["path"] == "bundle B"
    incoming(tmp_path, "B", "bundle/a")
    two = incoming(tmp_path, "B", "bundle/b")
    repair_paths(repo)
    assert repo.load_main_config()["bundle"]["B"]["path"] == "bundle B"
    two.unlink()
    repair_paths(repo)
    assert repo.load_main_config()["bundle"]["B"]["path"] == "./bundle/a"
    assert repo.load_main_config()["bundle"]["A"]["path"] == "bundle A"


def test_path_repair_cannot_overwrite_a_concurrent_correction(editor, tmp_path):
    _, repo, _ = editor
    (tmp_path / "bundle B/interface.json").unlink()
    incoming(tmp_path, "B", "bundle/auto")
    incoming(tmp_path, "B", "manual")
    save = repo.save_main_config
    index = repo.load_main_config()
    index["bundle"]["B"]["path"] = "./manual"

    def commit(candidate, **kw):
        assert save(index)
        return save(candidate, **kw)

    with patch.object(repo, "save_main_config", side_effect=commit):
        repair_paths(repo)
    assert repo.load_main_config() == index


def test_shutdown_cancels_pending_copy_and_waits_before_return(
    catalog, tmp_path, editor
):
    c, repo, _ = editor
    before = repo.main_config_path.read_bytes()
    started = threading.Event()
    release = threading.Event()
    file = incoming(tmp_path)

    def copying(*args, **kwargs):
        started.set()
        release.wait(3)

    async def run():
        with patch("app.desktop.bundles.shutil.copytree", side_effect=copying):
            catalog.submit_import(file, "")
            assert await asyncio.to_thread(started.wait, 3)
            c.begin_shutdown()
            close = asyncio.create_task(c.close())
            await asyncio.sleep(0)
            assert not close.done()
            release.set()
            assert not await close

    asyncio.run(run())
    assert file.is_file()
    assert repo.main_config_path.read_bytes() == before
    assert not (tmp_path / "bundle/Example").exists()
    assert not list((tmp_path / "bundle").glob(".import-*"))


def test_deletion_revalidates_related_configs_and_removes_them_together(
    catalog, editor, tmp_path
):
    c, repo, _ = editor
    stale = catalog.plan_removal("A")
    copy = repo.load_config("A")
    copy.update({"item_id": "A2", "name": "Second configuration"})
    repo.save_config("A2", copy)
    main = repo.load_main_config()
    main["config_list"].append("A2")
    repo.save_main_config(main)
    c._config_service.load_main_config()
    with pytest.raises(BundleError):
        catalog.remove(stale)
    assert repo.load_main_config() == main
    with repo.execution("A2"), pytest.raises(ConfigBusy):
        catalog.remove(catalog.plan_removal("A"))
    assert repo.load_main_config() == main
    assert repo.config_path("A").is_file()
    gone = []
    c.view_signals.config_removed.connect(gone.append)
    with patch.object(
        c._config_repo, "save_main_config", wraps=c._config_repo.save_main_config
    ) as save:
        catalog.remove(catalog.plan_removal("A"))
    assert save.call_count == 1
    assert gone == ["A", "A2"]
    assert c.runtime.config_id == c.configs.current_config_id == "B"
    assert c.tasks.interface["name"] == "project B"
    assert repo.list_configs() == ["B"] and c.configs.list_bundles() == ["B"]
    assert all(not repo.config_path(k).exists() for k in gone)
    assert (tmp_path / "bundle A/interface.json").is_file()
    with pytest.raises(BundleError):
        catalog.remove(catalog.plan_removal("B"))
    assert repo.config_path("B").is_file()


@pytest.mark.parametrize(
    "failure",
    ["cli", "preview", "save", "replacement", "activation", "update", "unknown"],
)
def test_delete_refusal_preserves_index_and_files(catalog, editor, tmp_path, failure):
    c, repo, _ = editor
    before = repo.load_main_config()
    request = catalog.plan_removal("A")
    if failure == "replacement":
        (tmp_path / "bundle B/interface.json").write_text("{")
    if failure == "unknown":
        (repo.config_path("B")).write_text("{")
    if failure == "update":
        c.updates.hold_restart("blocked")
    with (
        bundle_lock(tmp_path / ("bundle A" if failure == "cli" else "other")),
        patch.object(c._instances, "in_use", return_value=failure == "preview"),
        patch.object(
            c._config_repo,
            "save_main_config",
            return_value=False if failure == "save" else None,
            side_effect=None if failure == "save" else c._config_repo.save_main_config,
        ),
        patch.object(
            c,
            "_activate_runtime_context",
            side_effect=RuntimeError if failure == "activation" else None,
        ),
        pytest.raises((ConfigBusy, BundleError)),
    ):
        catalog.remove(request)
    assert c.runtime.config_id == c.configs.current_config_id == "A"
    assert c.configs.list_bundles() == ["A", "B"]
    assert c.tasks.interface["name"] == "project A"
    assert repo.load_main_config() == before
    assert all(repo.config_path(k).is_file() for k in ("A", "B"))


def dispose(widget):
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_selection_license_welcome_and_refresh_follow_the_same_key(
    catalog, editor, tmp_path
):
    from PySide6.QtWidgets import QDialog
    from qfluentwidgets import BodyLabel

    from app.view.bundle_interface import BundleInterface

    c, _, _ = editor
    path = tmp_path / "bundle B/interface.json"
    source = json.loads(path.read_text())
    source.update(
        {
            "license": "license B",
            "welcome": "hello from B",
            "description": "original description",
        }
    )
    path.write_text(json.dumps(source))
    page = BundleInterface(c)
    try:
        assert not page.welcome_button.isEnabled()
        page.list_widget.setCurrentRow(1)
        assert page.model.current is not None
        assert page.model.current.key == "B"
        for button, message in [
            (page.license_button, "license B"),
            (page.welcome_button, "hello from B"),
        ]:
            button.click()
            dialog = next(d for d in page.findChildren(QDialog) if d.isVisible())
            assert dialog.windowTitle().endswith(" - B")
            assert any(
                message in label.text() for label in dialog.findChildren(BodyLabel)
            )
            dialog.reject()
        source["description"] = "description after update"
        path.write_text(json.dumps(source))
        old = page.rows["B"]
        c.view_signals.bundle_refreshed.emit(str(path.parent))
        assert page.list_widget.currentRow() == 1
        assert page.model.current is not None
        assert page.detail is not None
        assert page.model.current.key == "B"
        assert any(
            "description after update" in label.text()
            for label in page.detail.findChildren(BodyLabel)
        )
        with patch.object(c.updates, "bundle") as run:
            old.update_button.click()
            run.assert_not_called()
        catalog.remove(catalog.plan_removal("B"))
        assert not page.model.current and not page.detail
        assert page.list_widget.count() == 1
        assert not page.license_button.isEnabled()
        assert page.list_widget.item(0).data(Qt.ItemDataRole.UserRole) == "A"
    finally:
        dispose(page)


def test_add_dialog_cancelled_operation_and_retry(catalog, tmp_path):
    from PySide6.QtWidgets import QWidget

    from app.view.bundle_interface.add_bundle import AddBundleDialog

    owner = QWidget()
    file = incoming(tmp_path)
    dialog = AddBundleDialog(catalog, owner)
    dialog.path_edit.setText(str(file))
    imported = []
    dialog.imported.connect(imported.append)

    async def add():
        dialog.yesButton.click()
        assert not dialog.yesButton.isEnabled()
        dialog.reject()
        await catalog.wait_idle()
        assert not imported and file.is_file()
        fresh = AddBundleDialog(catalog, owner)
        fresh.path_edit.setText(str(file))
        fresh.imported.connect(imported.append)
        fresh.yesButton.click()
        fresh.yesButton.click()
        await catalog.wait_idle()
        assert imported == ["Example"]
        from PySide6.QtTest import QTest

        QTest.qWait(200)
        assert fresh.result() == fresh.DialogCode.Accepted

    try:
        asyncio.run(add())
    finally:
        dispose(owner)


def test_bundle_actions_are_inert_before_enable(editor, tmp_path, monkeypatch):
    from app.view.bundle_interface import BundleInterface

    c, repo, _ = editor
    read = cfg.get
    monkeypatch.setattr(
        cfg,
        "get",
        lambda key: False if key is cfg.multi_resource_adaptation else read(key),
    )
    before = repo.load_main_config()
    page = BundleInterface(c)
    try:
        assert not page.add_bundle_button.isEnabled()
        assert not page.update_all_button.isEnabled()
        with pytest.raises(BundleError):
            c.bundles.remove(c.bundles.plan_removal("B"))
        assert submit(c.bundles, incoming(tmp_path))[1]
        assert repo.load_main_config() == before
    finally:
        dispose(page)


def test_bundle_selection_and_progress_stay_local(catalog, editor):
    from dataclasses import replace
    from unittest.mock import PropertyMock

    from app.desktop.contracts import (
        UpdateKind,
        UpdateProgress,
        UpdateSource,
        UpdateTarget,
    )
    from app.view.bundle_interface import BundleInterface

    page = BundleInterface(editor[0])
    page.resize(1170, 760)
    page.show()
    QApplication.processEvents()
    try:
        a, b = page.rows["A"], page.rows["B"]
        for i in range(20):
            page.list_widget.setCurrentRow(i % 2)
            assert page.model.current is not None
            assert page.detail_card.key == page.model.current.key
            assert (a.selection.goal, b.selection.goal) == (1 - i % 2, i % 2)
        old = page.detail
        page.list_widget.setCurrentRow(0)
        assert old is not None
        assert old.isHidden() and page.detail_card.key == "A"
        assert a.height() == b.height() == 64
        buttons = (a.update_button, a.update_log_button, a.delete_button)
        rects = [button.geometry() for button in buttons]
        target = UpdateTarget(
            "old",
            UpdateSource.MANUAL,
            UpdateKind.BUNDLE,
            "A",
            "A",
            catalog.get("A").directory,
            "",
            "",
        )
        with patch.object(
            type(editor[0].updates), "progress_snapshot", new_callable=PropertyMock
        ) as snapshot:

            def show(*states):
                snapshot.return_value = states
                editor[0].updates.changed.emit()
                QApplication.processEvents()
                assert page.rows["B"] is b and b.progress.goal == 0
                assert b.version_label.text() == b.bundle_version
                assert [button.geometry() for button in buttons] == rects

            show(
                UpdateProgress(
                    replace(target, source=UpdateSource.CHECK),
                    True,
                    received=5,
                    total=10,
                )
            )
            assert a.progress.goal == 0 and a.delete_button.isEnabled()
            show(UpdateProgress(target))
            assert not a.delete_button.isEnabled() and a.update_button.isEnabled()
            show(UpdateProgress(target, True, received=8, total=10))
            assert a.progress.goal == 0.8 and a.version_label.text() == "80%"
            show(UpdateProgress(target, True, cancelling=True))
            assert not a.update_button.isEnabled() and a.progress.goal == 0
            show(
                UpdateProgress(
                    replace(target, operation_id="new"), True, received=1, total=20
                )
            )
            assert a.progress.value <= 0.05 and a.version_label.text() == "5%"
            assert a.update_button.isEnabled()
            show()
            assert a.progress.value == 0 and a.version_label.text() == a.bundle_version
            assert a.delete_button.isEnabled() and page.detail_card.key == "A"
    finally:
        dispose(page)
