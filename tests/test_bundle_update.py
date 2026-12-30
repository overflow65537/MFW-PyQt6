"""Exercise real bundle files and update entry points without network or devices."""

import asyncio
import json
import shutil
import threading
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4
from zipfile import ZipFile

import pytest
from core_case import CoreCase

from app.core.config.locks import ConfigBusy, bundle_lock
from app.core.model import CoreError
from app.desktop.contracts import UpdateKind, UpdateOutcome, UpdateSource, UpdateTarget
from app.utils.local_update import pending_update, stage_local_update_package
from app.utils.update import MultiResourceUpdate, Update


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


@pytest.fixture(params=[Update, MultiResourceUpdate])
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

    def create():
        target = UpdateTarget(
            uuid4().hex,
            UpdateSource.MANUAL,
            UpdateKind.PROJECT if request.param is Update else UpdateKind.BUNDLE,
            "A",
            "demo",
            bundle,
            "demo",
            "v1",
        )
        with patch.object(Update, "Mirror_ckd", return_value=""):
            updater = request.param(target, interface)
        updater.latest_update_version = "v2"
        updater.check_update = Mock(
            return_value={
                "url": "local",
                "source": "github",
                "update_type": "incremental",
            }
        )
        updater.check_for_hotfix = Mock(return_value=True)

        def download(_, directory, *_args, **_kwargs):
            assert directory == tmp_path / "update/staging" / target.operation_id
            return Path(shutil.copy2(archive, directory / "update.zip")), None

        updater.download_file = Mock(side_effect=download)
        updater.get_proxy_data = Mock(return_value=None)
        return updater

    with patch("app.utils.update.signalBus") as bus:
        yield create, bundle, bus


def files(bundle: Path):
    return {
        p.relative_to(bundle): p.read_bytes() for p in bundle.rglob("*") if p.is_file()
    }


def test_busy_bundle_rejects_both_update_paths_and_retry_succeeds(hotfix):
    create, bundle, bus = hotfix
    updater = create()
    before = files(bundle)
    with bundle_lock(bundle):
        updater.run()
    assert updater.result.outcome == UpdateOutcome.FAILED
    assert updater.files_released
    bus.coordinator_reinit_requested.emit.assert_not_called()
    assert files(bundle) == before

    updater = create()
    with patch(
        "app.core.utils.resource_hash.apply_resource_hashes_to_interface",
        return_value=0,
    ):
        updater.run()
    assert updater.result.outcome == UpdateOutcome.APPLIED
    bus.coordinator_reinit_requested.emit.assert_called_once()
    assert json.loads((bundle / "interface.json").read_text())["version"] == "v2"
    assert (bundle / "res/keep").read_text() == "old"
    assert (bundle / "agent/new.py").is_file()
    assert not (bundle / "agent/old.py").exists()
    for prefix in ("res", "extra"):
        assert not (bundle / prefix / "pipeline/old.json").exists()
        assert (bundle / prefix / "pipeline/new.json").is_file()


def test_update_failure_restores_old_bundle_before_unlock(hotfix):
    create, bundle, bus = hotfix
    updater = create()
    before = files(bundle)

    def fail(*_):
        with pytest.raises(ConfigBusy), bundle_lock(bundle):
            pytest.fail("reader entered mid-update")
        assert (bundle / "agent/new.py").exists()
        raise OSError("injected sync failure")

    with patch(
        "app.utils.update.sync_interface_after_hotfix", side_effect=fail
    ) as sync:
        updater.run()
    sync.assert_called_once()
    assert updater.result.outcome == UpdateOutcome.FAILED
    assert updater.files_released
    bus.coordinator_reinit_requested.emit.assert_not_called()
    with bundle_lock(bundle):
        assert files(bundle) == before


def test_incomplete_rollback_keeps_original_files(hotfix, tmp_path, monkeypatch):
    create, bundle, _ = hotfix
    updater = create()
    work = tmp_path / "work"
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
        patch("app.utils.update.sync_interface_after_hotfix", return_value=False),
        pytest.raises(RuntimeError, match="sync hotfix"),
    ):
        updater._install_hotfix(bundle, staged, backup)
    assert updater.recovery == backup
    assert (updater.recovery / "interface.json").read_bytes() == original
    assert (bundle / "res/pipeline/old.json").read_text() == "old"


@pytest.mark.parametrize(
    "outcome", [UpdateOutcome.APPLIED, UpdateOutcome.CANCELLED, UpdateOutcome.FAILED]
)
def test_hotfix_keeps_a_pending_installer_and_other_staging(hotfix, tmp_path, outcome):
    create, _, _ = hotfix
    with ZipFile(tmp_path / "waiting.zip", "w") as archive:
        archive.writestr("app.exe", "old")
    pending = stage_local_update_package(tmp_path / "waiting.zip", version="v10")
    original = files(pending.parent)
    other = tmp_path / "update/staging/unrelated/keep"
    other.parent.mkdir()
    other.write_text("keep")
    updater = create()
    if outcome == UpdateOutcome.CANCELLED:
        download = updater.download_file.side_effect

        def cancel(*args, **kwargs):
            result = download(*args, **kwargs)
            updater.stop()
            return result

        updater.download_file.side_effect = cancel
    with patch(
        "app.utils.update.sync_interface_after_hotfix",
        return_value=outcome != UpdateOutcome.FAILED,
    ):
        updater.run()
    assert updater.result.outcome == outcome
    assert updater.files_released
    assert pending_update().metadata["version"] == "v10"
    assert files(pending.parent) == original
    assert other.read_text() == "keep"
    assert not (other.parent.parent / updater.target.operation_id).exists()


def test_incomplete_rollback_returns_real_recovery_path(hotfix, monkeypatch):
    create, bundle, _ = hotfix
    updater = create()
    original = (bundle / "interface.json").read_bytes()
    copy = shutil.copy2

    def fail_restore(src, dst, *args, **kwargs):
        if Path(src).parent.name == "backup" and Path(src).name == "interface.json":
            raise PermissionError("locked")
        return copy(src, dst, *args, **kwargs)

    monkeypatch.setattr(shutil, "copy2", fail_restore)
    with patch("app.utils.update.sync_interface_after_hotfix", return_value=False):
        updater.run()
    result = updater.result
    assert result.outcome == UpdateOutcome.FAILED
    assert str(result.recovery) in result.message
    assert (result.recovery / "interface.json").read_bytes() == original
