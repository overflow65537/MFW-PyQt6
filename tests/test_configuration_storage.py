"""Integration tests for shared disk state. No desktop imports."""

import os
import subprocess
import sys

import pytest

from app.core.config.locks import ConfigBusy, bundle_lock
from app.core.config.repository import JsonConfigRepository
from app.core.item import ConfigItem, TaskItem
from app.core.run_rule import STATE_KEY


@pytest.fixture
def repo(tmp_path):
    db = JsonConfigRepository.at(tmp_path)
    db.save_main_config({"config_list": ["A", "B"], "bundle": {"demo": {"path": "./"}}})
    for key in ("A", "B"):
        item = ConfigItem(
            key, key, [TaskItem("Daily", "T", True, {"v": 1})], [], "demo"
        )
        db.save_config(key, item.to_dict())
    return db


def test_readonly_listing_does_not_bootstrap(tmp_path):
    assert JsonConfigRepository.at(tmp_path).list_configs() == []
    assert not (tmp_path / "config").exists()


def test_save_snapshot_isolated_and_includes_concurrent_runtime_edits(repo, monkeypatch):
    editor = repo.get("A")
    running = repo.get("A")
    running.tasks[0].task_option[STATE_KEY] = {"success": 2}
    assert repo.save_config("A", running.to_dict(), original=running._original) is True
    editor.tasks[0].is_checked = False
    loads = []
    load = repo._load_json

    def read(path):
        loads.append(path)
        return load(path)

    monkeypatch.setattr(repo, "_load_json", read)
    committed = repo.save_config(
        "A", editor.to_dict(), original=editor._original, return_snapshot=True
    )
    assert loads == [repo.config_path("A")]
    assert committed.to_dict() == committed._original == repo.get("A").to_dict()
    assert not committed.tasks[0].is_checked
    assert committed.tasks[0].task_option[STATE_KEY] == {"success": 2}
    editor.tasks[0].task_option["v"] = 10
    assert committed.tasks[0].task_option["v"] == 1
    committed.tasks[0].task_option["v"] = 20
    assert committed._original["tasks"][0]["task_option"]["v"] == 1


def test_snapshot_not_returned_after_failed_write_or_invalid_merge(repo, monkeypatch):
    before = repo.load_config("A")
    with pytest.raises(ValueError, match="Invalid task list"):
        repo.save_config("A", {"tasks": "bad"}, return_snapshot=True)
    monkeypatch.setattr(repo, "_save_json", lambda *args: False)
    assert repo.save_config("A", {"name": "wrong"}, return_snapshot=True) is False
    assert repo.load_config("A") == before


def test_scope_and_reentry(repo, tmp_path):
    alias = JsonConfigRepository.at(tmp_path / "config" / "..")
    independent = JsonConfigRepository.at(tmp_path / "other")
    with repo.execution("A"), alias.execution("B"), independent.execution("A"):
        with pytest.raises(ConfigBusy):
            with alias.execution("A"):
                pytest.fail("entered twice")
    with alias.execution("A"):
        pass


@pytest.mark.parametrize("updating", [False, True])
def test_bundle_lock_across_hosts_and_abrupt_exit(tmp_path, updating):
    script = """
import os, sys
from pathlib import Path
from app.core.config.locks import bundle_lock
with bundle_lock(Path(sys.argv[1]), update=bool(int(sys.argv[2]))):
    print("ready", flush=True)
    sys.stdin.readline()
    os._exit(77)
"""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    alias = bundle / "interface.json"
    with subprocess.Popen(
        [sys.executable, "-c", script, os.fspath(bundle), str(int(updating))],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as owner:
        try:
            assert owner.stdout is not None
            assert owner.stdout.readline().strip() == "ready"
            with bundle_lock(tmp_path / "another", update=True):
                with pytest.raises(ConfigBusy), bundle_lock(alias, update=True):
                    pytest.fail("concurrent writer")
                if updating:
                    with pytest.raises(ConfigBusy), bundle_lock(alias):
                        pytest.fail("concurrent reader during update")
                else:
                    with bundle_lock(alias), bundle_lock(bundle):
                        pass
            owner.communicate("\n", timeout=10)
            assert owner.returncode == 77
        finally:
            if owner.poll() is None:
                owner.kill()
    with bundle_lock(bundle, update=True):
        with pytest.raises(ConfigBusy), bundle_lock(bundle):
            pytest.fail("in-process reader during update")


HOLDER = """
from app.core.config.repository import JsonConfigRepository
import sys,os
with JsonConfigRepository.at(sys.argv[1]).execution("A"):
    print("ready", flush=True)
    if sys.stdin.readline().strip() == "crash":
        os._exit(77)
"""


@pytest.mark.parametrize("crash", [True, False])
def test_execution_ownership_survives_contention_and_recovers(repo, tmp_path, crash):
    with subprocess.Popen(
        [sys.executable, "-c", HOLDER, os.fspath(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as owner:
        try:
            assert owner.stdout is not None
            assert owner.stdout.readline().strip() == "ready"
            with repo.execution("B"):
                with pytest.raises(ConfigBusy):
                    with repo.execution("A"):
                        pytest.fail("should be busy")
            owner.communicate("crash\n" if crash else "exit\n", timeout=10)
            assert owner.returncode == (77 if crash else 0)
        finally:
            if owner.poll() is None:
                owner.kill()
    with repo.execution("A"):
        pass


def test_write_lock_merges_concurrent_processes(repo, tmp_path):
    script = """
import sys
from app.core.config.repository import JsonConfigRepository
repo = JsonConfigRepository.at(sys.argv[1])
def add(config):
    data = config.tasks[0].task_option
    data['count'] = data.get('count', 0) + 1
    return True
for _ in range(15):
    repo.update('A', add)
"""
    processes = [
        subprocess.Popen([sys.executable, "-c", script, os.fspath(tmp_path)])
        for _ in range(3)
    ]
    for process in processes:
        assert process.wait(timeout=30) == 0
    assert repo.get("A").tasks[0].task_option["count"] == 45


def test_edit_does_not_revert_run_writeback(repo):
    edit = repo.get("A")
    edit.tasks[0].task_option["v"] = 2
    record = {"successes": ["2026-12-29T14:22:01"]}

    def update(live):
        live.tasks[0].task_option[STATE_KEY] = record
        return True

    repo.update("A", update)
    repo.save_config("A", edit.to_dict(), original=edit._original)
    assert repo.get("A").tasks[0].task_option == {"v": 2, STATE_KEY: record}


def test_stale_index_preserves_concurrent_edit(repo):
    old = repo.load_main_config()
    new = repo.load_main_config()
    new["config_list"].append("C")
    new["bundle"]["demo"]["path"] = "new-location"
    repo.save_main_config(new)
    repo.save_main_config({**old, "curr_config_id": "A"}, original=old)
    assert repo.load_main_config() == {**new, "curr_config_id": "A"}


def test_lock_io_error_is_not_a_busy_result(repo):
    base = repo.configs_dir / ".locks" / "A.run"
    base.mkdir(exist_ok=True)
    with pytest.raises(OSError):
        with repo.execution("A"):
            pytest.fail("entered without a lock")
    base.rmdir()
    with repo.execution("A"):
        pass


@pytest.mark.parametrize("value", ["", "/", r"..\x", "..", "item:stream", "foo."])
def test_ids_are_not_paths(repo, value):
    with pytest.raises(ValueError):
        repo.config_path(value)


def test_runtime_write_keeps_unknown_fields_and_missing_default_fields(repo):
    raw = repo.load_config("A")
    raw.update(future_version={"extra": 1})
    del raw["interface_task_list_materialized"]
    raw["tasks"][0]["future_feature"] = True
    repo.save_config("A", raw)

    def change(c):
        c.tasks[0].task_option["v"] = 42
        return True

    repo.update("A", change)
    raw["tasks"][0]["task_option"]["v"] = 42
    assert repo.load_config("A") == raw
    edit = repo.get("A")
    edit.interface_task_list_materialized = True
    repo.save_config("A", edit.to_dict(), original=edit._original)
    assert repo.load_config("A") == {**raw, "interface_task_list_materialized": True}


def test_field_edit_does_not_reorder_or_delete_concurrently_inserted_tasks(repo):
    edit = repo.get("A")
    edit.tasks[0].task_option["v"] = 2
    latest = repo.get("A")
    latest.tasks.insert(0, TaskItem("New", "NEW", True, {}))
    repo.save_config("A", latest.to_dict())
    repo.save_config("A", edit.to_dict(), original=edit._original)
    result = repo.get("A").tasks
    assert [t.item_id for t in result] == ["NEW", "T"]
    assert result[-1].task_option["v"] == 2


def test_recover_rechecks_ownership_and_keeps_original_bytes(repo, monkeypatch):
    path = repo.config_path("A")
    original = path.read_bytes()
    replacement = ConfigItem("Default", "A", [], [], "demo")
    path.write_bytes(b"{bad")
    with repo.execution("A"), pytest.raises(ConfigBusy):
        repo.replace_broken(replacement)

    def fail(*args):
        raise OSError("backup failed")

    with monkeypatch.context() as mp:
        mp.setattr("app.core.config.repository.shutil.copy2", fail)
        with pytest.raises(OSError, match="backup failed"):
            repo.replace_broken(replacement)
    assert path.read_bytes() == b"{bad"
    path.write_bytes(original)
    assert repo.replace_broken(replacement) is None
    assert path.read_bytes() == original
    assert not list(path.parent.glob("*.broken.*"))
    path.write_bytes(b"{bad")
    backup = repo.replace_broken(replacement)
    assert backup.read_bytes() == b"{bad"
    assert repo.get("A").name == "Default"
    assert repo.list_configs() == ["A", "B"]
