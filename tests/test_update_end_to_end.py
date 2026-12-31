"""Run the real desktop queue, worker, providers, installer and editor reload."""

import json
from threading import get_ident

from PySide6.QtCore import QEventLoop, QTimer
from update_http import OfflineHttp, github, mirror, package

from app.common.config import cfg
from app.desktop.contracts import UpdateOutcome, UpdateSource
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
