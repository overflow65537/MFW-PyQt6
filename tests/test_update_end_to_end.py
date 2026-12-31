"""Run the real desktop queue, worker, providers, installer and editor reload."""

import json
from threading import get_ident

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from update_http import OfflineHttp, github, mirror, package

from app.common.config import cfg
from app.desktop.contracts import UpdateKind, UpdateOutcome, UpdateSource
from app.utils.crypto import crypto_manager


def test_check_then_install_with_a_real_worker(editor, monkeypatch, tmp_path):
    desktop, repo, _ = editor
    path = tmp_path / "bundle A"
    pipeline = path / "res/pipeline"
    pipeline.mkdir()
    (pipeline / "old.json").write_text("{}")
    interface = {
        **json.loads((path / "interface.json").read_text()),
        "github": "https://github.com/test/demo",
        "mirrorchyan_rid": "demo",
    }
    original = repo.load_config("A")
    other = (tmp_path / "bundle B/interface.json").read_bytes()
    settings = {cfg.Mcdk: "test", cfg.force_github: False, cfg.github_api_key: ""}
    get = cfg.get
    monkeypatch.setattr(
        cfg, "get", lambda key: settings[key] if key in settings else get(key)
    )
    monkeypatch.setattr(crypto_manager, "decrypt_payload", lambda _: b"fixture")

    http = OfflineHttp(monkeypatch)
    thread_ids = []

    def metadata():
        thread_ids.append(get_ident())
        return mirror("v2", content=package(), url="https://cdn.invalid/unused")

    def retry():
        thread_ids.append(get_ident())
        assert (pipeline / "old.json").is_file()
        return github("v3")

    http.replies.extend(
        [
            metadata,
            mirror("v3", content=b"broken"),
            b"broken",
            retry,
            package(
                **{
                    "repo/assets/interface.json": json.dumps(interface),
                    "repo/assets/res/pipeline/entry.json": '{"EntryA": {}}',
                }
            ),
        ]
    )
    updates = desktop.updates
    refreshed, results, batches = [], [], []
    desktop.view_signals.bundle_refreshed.connect(refreshed.append)
    updates.completed.connect(results.append)
    updates.batch_finished.connect(batches.append)
    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    updates.batch_finished.connect(lambda _: loop.quit() if len(batches) == 2 else None)
    check = updates.bundle(UpdateSource.CHECK, "A", path, interface)
    assert updates.bundle(UpdateSource.CHECK, "A", path, interface) == check
    install = updates.bundle(UpdateSource.MANUAL, "A", path, interface)
    timer.start(10000)
    loop.exec()
    timer.stop()

    assert not updates.active
    assert [result.target for result in results] == [check, install]
    assert [batch.results for batch in batches] == [(results[0],), (results[1],)]
    assert [result.outcome for result in results] == [
        UpdateOutcome.AVAILABLE,
        UpdateOutcome.APPLIED,
    ]
    assert [result.version for result in results] == ["v2", "v3"]
    assert len(thread_ids) == 2 and get_ident() not in thread_ids
    assert http.paths == [
        "/api/resources/demo/latest",
        "/api/resources/demo/latest",
        "/mirror.zip",
        "/repos/test/demo/releases/tags/v3",
        "/repos/test/demo/zipball/v3",
    ]
    assert [call[2]["current_version"] for call in http.calls[:2]] == [["v1.0.0"], [""]]
    assert [call[2]["cdk"] for call in http.calls[:2]] == [["fixture"], ["fixture"]]
    assert "cdn.invalid" not in repr(results)
    assert refreshed == [str(path)]
    assert desktop.tasks.interface["version"] == "v3"
    assert (pipeline / "entry.json").is_file() and not (pipeline / "old.json").exists()
    assert repo.load_config("A") == original
    assert (tmp_path / "bundle B/interface.json").read_bytes() == other
    assert not list((tmp_path / "update/staging").iterdir())


@pytest.mark.parametrize("broken_overlay", [False, True])
def test_project_hotfix_removes_retired_default_before_native_load(
    editor, monkeypatch, tmp_path, broken_overlay
):
    """MPA v3.14.21 -> v3.14.24 through the desktop queue and real Maa resource loader."""
    desktop, _, _ = editor
    bundle = tmp_path / "bundle A"
    interface = bundle / "interface.json"
    base = bundle / "resource/base"
    (base / "pipeline").mkdir(parents=True)
    default = base / "default_pipeline.json"
    default.write_text(json.dumps({"Default": {"on_error": ["返回主菜单_err"]}}))
    old = base / "pipeline/old.json"
    old.write_text(json.dumps({"返回主菜单_err": {"on_error": []}}))
    settings = {"update_flag": "v4.9.9", "embedded": True}
    (bundle / "CFA_setting.json").write_text(json.dumps(settings))
    original = {
        **json.loads(interface.read_text()),
        "version": "v3.14.21",
        "github": "https://github.com/test/demo",
        "resource": [{"name": "Default", "path": ["./resource/base"]}],
    }
    interface.write_text(json.dumps(original))
    desktop._refresh_current_editor()
    options = {
        cfg.multi_resource_adaptation: False,
        cfg.force_github: True,
        cfg.github_api_key: "",
    }
    get = cfg.get
    monkeypatch.setattr(
        cfg, "get", lambda key: options[key] if key in options else get(key)
    )

    def snapshot():
        return {
            p.relative_to(bundle): p.read_bytes()
            for p in bundle.rglob("*")
            if p.is_file()
        }

    before = snapshot()
    candidate = {
        **original,
        "version": "v3.14.24",
        "resource": [
            *original["resource"],
            {"name": "en_US", "path": ["./resource/base", "./resource/en_US"]},
        ],
    }
    overlay = {"English": {"next": ["Removed"]} if broken_overlay else {}}
    payload = package(
        **{
            "repo/interface.json": json.dumps(candidate),
            "repo/resource/base/pipeline/new.json": '{"EntryA": {}}',
            "repo/resource/en_US/pipeline/entry.json": json.dumps(overlay),
            "repo/resource/en_US/default_pipeline.jsonc": "// overlay\n{}",
        }
    )
    http = OfflineHttp(monkeypatch)
    http.replies.extend([github("v3.14.24"), settings, payload])
    updates = desktop.updates
    results, notices, refreshed = [], [], []
    updates.completed.connect(results.append)
    updates.notice.connect(lambda level, _: notices.append(level))
    desktop.view_signals.bundle_refreshed.connect(refreshed.append)
    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    updates.batch_finished.connect(lambda _: loop.quit())
    target = updates.application(UpdateSource.MANUAL)
    timer.start(10000)
    loop.exec()
    timer.stop()

    assert target.kind == UpdateKind.PROJECT
    assert http.paths[-1] == "/repos/test/demo/zipball/v3.14.24"
    (result,) = results
    assert not updates.active and not list((tmp_path / "update/staging").iterdir())
    if broken_overlay:
        assert result.outcome == UpdateOutcome.FAILED and not result.version
        assert notices == ["error"] and not refreshed and not result.recovery
        assert desktop.tasks.interface["version"] == "v3.14.21"
        assert snapshot() == before and not (bundle / "resource/en_US").exists()
    else:
        assert result.outcome == UpdateOutcome.APPLIED
        assert notices == ["success"] and refreshed == [str(bundle)]
        assert not default.exists() and not old.exists()
        assert (base / "pipeline/new.json").is_file()
        assert desktop.tasks.interface["version"] == result.version == "v3.14.24"
        assert all(
            item["hash"] for item in json.loads(interface.read_text())["resource"]
        )
