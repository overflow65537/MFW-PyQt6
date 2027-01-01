"""Exercise real bundle files and update entry points without network or devices."""

import asyncio
import json
import shutil
import threading
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

import pytest
from core_case import CoreCase
from update_http import OfflineHttp, github, require_pending_update

from app.core.config.locks import ConfigBusy, bundle_lock
from app.core.model import CoreError
from app.desktop.contracts import UpdateKind, UpdateOutcome, UpdateSource, UpdateTarget
from app.desktop.update_request import prepare_request
from app.desktop.update_worker import UpdateWorker
from app.update import hotfix as hotfix_transaction
from app.utils.local_update import Staging, stage_local_update_package


class BundleOwnershipTests(CoreCase):
    async def test_run_holds_bundle_until_cleanup_and_manual_preview_has_its_own_use(
        self,
    ):
        self.write()
        bundle = self.root / "bundle A"
        entered, release = threading.Event(), threading.Event()

        def cleanup(**_):
            entered.set()
            release.wait(5)

        self.native.release.side_effect = cleanup
        task = asyncio.create_task(self.core.run())
        try:
            await self.wait_for(entered)
            with self.assertRaises(ConfigBusy), bundle_lock(bundle, update=True):
                self.fail("writer entered before cleanup")
        finally:
            release.set()
        self.assertTrue((await task).ok)
        with (
            bundle_lock(bundle, update=True),
            self.assertRaisesRegex(CoreError, "BUNDLE_BUSY"),
        ):
            await self.core.monitor()
        preview = await self.core.monitor()
        self.assertTrue((await self.core.run()).ok)
        with self.assertRaises(ConfigBusy), bundle_lock(bundle, update=True):
            self.fail("writer entered during manual preview")
        await preview.close()
        with bundle_lock(bundle, update=True):
            pass

    async def test_confirmation_protects_bundle_before_controller_exists(self):
        self.write(trusted=False)
        bundle = self.root / "bundle A"
        entered = asyncio.Event()

        async def ask(_):
            entered.set()
            await asyncio.Future()

        core = self.make_core(interact=ask)
        task = asyncio.create_task(core.run())
        await asyncio.wait_for(entered.wait(), 3)
        try:
            with self.assertRaises(ConfigBusy), bundle_lock(bundle, update=True):
                self.fail("writer entered during confirmation")
            with bundle_lock(bundle), bundle_lock(self.root / "another", update=True):
                pass
        finally:
            await core.stop()
            await task
        with bundle_lock(bundle, update=True):
            pass


@pytest.fixture(params=[UpdateKind.PROJECT, UpdateKind.BUNDLE])
def hotfix(tmp_path, monkeypatch, request):
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "demo"
    interface = {
        "name": "demo",
        "version": "v1",
        "mirrorchyan_multiplatform": True,
        "github": "https://github.com/test/demo",
        "resource": [{"name": "main", "path": ["res"]}],
        "controller": [{"name": "device", "attach_resource_path": ["extra"]}],
    }
    for name in (
        "res/pipeline/old.json",
        "extra/pipeline/old.json",
        "agent/old.py",
        "res/keep",
    ):
        target = bundle / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text("old")
    (bundle / "interface.json").write_text(json.dumps(interface))
    archive = tmp_path / "package.zip"
    with ZipFile(archive, "w") as f:
        f.writestr(
            "demo/assets/interface.json", json.dumps({**interface, "version": "v2"})
        )
        f.writestr("demo/assets/res/pipeline/new.json", "{}")
        f.writestr("demo/assets/extra/pipeline/new.json", "{}")
        f.writestr("demo/assets/res/added", "new")
        f.writestr("demo/agent/new.py", "pass")

    http = OfflineHttp(monkeypatch)
    (bundle / "CFA_setting.json").write_text('{"update_flag": "1"}')

    def create():
        target = UpdateTarget(
            uuid4().hex,
            UpdateSource.MANUAL,
            request.param,
            "A",
            "demo",
            bundle,
            "demo",
            "v1",
        )
        updater = UpdateWorker(prepare_request(target, interface))
        http.replies.append(github("v2", "demo.zip"))
        if target.kind == UpdateKind.PROJECT:
            http.replies.append({"update_flag": "1"})
        http.replies.append(archive.read_bytes())
        return updater

    return create, bundle


def files(bundle: Path):
    return {
        p.relative_to(bundle): p.read_bytes() for p in bundle.rglob("*") if p.is_file()
    }


def test_busy_bundle_rejects_both_update_paths_and_retry_succeeds(hotfix):
    create, bundle = hotfix
    updater = create()
    before = files(bundle)
    with bundle_lock(bundle):
        updater.run()
    assert updater.result.outcome == UpdateOutcome.FAILED
    assert updater.files_released
    assert files(bundle) == before

    updater = create()
    with patch(
        "app.core.utils.resource_hash.apply_resource_hashes_to_interface",
        return_value=0,
    ):
        updater.run()
    assert updater.result.outcome == UpdateOutcome.APPLIED
    assert json.loads((bundle / "interface.json").read_text())["version"] == "v2"
    assert (bundle / "res/keep").read_text() == "old"
    assert (bundle / "agent/new.py").is_file()
    assert not (bundle / "agent/old.py").exists()
    for prefix in ("res", "extra"):
        assert not (bundle / prefix / "pipeline/old.json").exists()
        assert (bundle / prefix / "pipeline/new.json").is_file()


def test_update_failure_restores_old_bundle_before_unlock(hotfix):
    create, bundle = hotfix
    updater = create()
    before = files(bundle)

    def fail(*_):
        with pytest.raises(ConfigBusy), bundle_lock(bundle):
            pytest.fail("reader entered mid-update")
        assert (bundle / "agent/new.py").exists()
        assert (bundle / "interface.json").read_bytes() == before[
            Path("interface.json")
        ]
        raise OSError("injected sync failure")

    with patch(
        "app.update.hotfix.sync_interface_after_hotfix", side_effect=fail
    ) as sync:
        updater.run()
    sync.assert_called_once()
    assert updater.result.outcome == UpdateOutcome.FAILED
    assert updater.files_released
    with bundle_lock(bundle):
        assert files(bundle) == before


def test_incomplete_rollback_keeps_original_files(hotfix, tmp_path, monkeypatch):
    create, bundle = hotfix
    updater = create()
    staging = Staging(updater.target.operation_id)
    work = staging.directory
    staged, backup = work / "staged", work / "backup"
    staged.mkdir(parents=True)
    original = (bundle / "interface.json").read_bytes()
    (staged / "interface.json").write_text("{}")
    copy = shutil.copy2

    def locked(src, dst, *args, **kwargs):
        if Path(src) == backup / "interface.json":
            raise PermissionError("file in use")
        return copy(src, dst, *args, **kwargs)

    monkeypatch.setattr(shutil, "copy2", locked)
    with (
        patch("app.update.hotfix.sync_interface_after_hotfix", return_value=False),
        pytest.raises(RuntimeError, match="sync hotfix"),
    ):
        hotfix_transaction.install(updater.request, staging, "v2", lambda: None)
    assert staging.recovery == backup
    assert (backup / "interface.json").read_bytes() == original
    assert (bundle / "res/pipeline/old.json").read_text() == "old"


@pytest.mark.parametrize(
    "outcome", [UpdateOutcome.APPLIED, UpdateOutcome.CANCELLED, UpdateOutcome.FAILED]
)
def test_hotfix_keeps_a_pending_installer_and_other_staging(hotfix, tmp_path, outcome):
    create, _ = hotfix
    with ZipFile(tmp_path / "waiting.zip", "w") as archive:
        archive.writestr("app.exe", "old")
    pending = stage_local_update_package(tmp_path / "waiting.zip", version="v10")
    assert pending is not None
    original = files(pending.parent)
    other = tmp_path / "update/staging/unrelated/keep"
    other.parent.mkdir()
    other.write_text("keep")
    updater = create()
    if outcome == UpdateOutcome.CANCELLED:
        updater.progress.connect(
            lambda event: (
                updater.stop()
                if event.received and event.received == event.total
                else None
            )
        )
    with patch(
        "app.update.hotfix.sync_interface_after_hotfix",
        return_value=outcome != UpdateOutcome.FAILED,
    ):
        updater.run()
    assert updater.result.outcome == outcome
    assert updater.files_released
    assert require_pending_update().metadata["version"] == "v10"
    assert files(pending.parent) == original
    assert other.read_text() == "keep"
    assert not (other.parent.parent / updater.target.operation_id).exists()


def test_incomplete_rollback_returns_real_recovery_path(hotfix, monkeypatch):
    create, bundle = hotfix
    updater = create()
    original = (bundle / "interface.json").read_bytes()
    copy = shutil.copy2

    def fail_restore(src, dst, *args, **kwargs):
        if Path(src).parent.name == "backup" and Path(src).name == "interface.json":
            raise PermissionError("locked")
        return copy(src, dst, *args, **kwargs)

    monkeypatch.setattr(shutil, "copy2", fail_restore)
    with patch("app.update.hotfix.sync_interface_after_hotfix", return_value=False):
        updater.run()
    result = updater.result
    assert result.outcome == UpdateOutcome.FAILED
    assert str(result.recovery) in result.message
    assert (result.recovery / "interface.json").read_bytes() == original
