"""Exercise the complete worker against the two fake HTTP origins."""

from uuid import uuid4

import pytest
from update_http import OfflineHttp, github, mirror, package, response

from app.common.config import cfg
from app.desktop.contracts import UpdateKind, UpdateOutcome, UpdateSource, UpdateTarget
from app.desktop.update_request import prepare_request
from app.desktop.update_worker import UpdateWorker
from app.utils.crypto import crypto_manager


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    http = OfflineHttp(monkeypatch)
    reads = []

    def run(
        source=UpdateSource.CHECK,
        rid="demo",
        force=False,
        cdk="dummy",
        repo="https://github.com/test/demo",
    ):
        target = UpdateTarget(
            uuid4().hex, source, UpdateKind.PROJECT, "A", "demo", tmp_path, "demo", "v1"
        )
        interface = {
            "name": "demo",
            "version": "v1",
            "mirrorchyan_rid": rid,
            "github": repo,
        }

        def read(key):
            if key is cfg.force_github:
                return force
            if key is cfg.Mcdk:
                reads.append("read")
                return cdk
            if key is cfg.resource_update_channel:
                return 2
            return ""

        def decrypt(value):
            reads.append("decrypt")
            return value.encode()

        monkeypatch.setattr(cfg, "get", read)
        monkeypatch.setattr(crypto_manager, "decrypt_payload", decrypt)
        worker = UpdateWorker(prepare_request(target, interface))
        worker.run()
        assert worker.files_released
        return worker.result

    return run, http, reads


def test_check_does_not_download_or_create_staging(scenario, tmp_path):
    run, http, reads = scenario
    http.replies.append(mirror(content=package(), cdk_expired_time=2000000000))
    result = run()
    assert result.outcome is UpdateOutcome.AVAILABLE
    assert result.version == "v2"
    assert reads == ["read", "decrypt"]
    assert http.hosts == ["mirrorchyan.com"]
    assert http.calls[0][2]["cdk"] == ["dummy"]
    assert "cdn.invalid" not in repr(result)
    assert not (tmp_path / "update/staging").exists()


@pytest.mark.parametrize("force,rid", [(True, "demo"), (False, ""), (False, "  ")])
def test_skip_mirror_before_credentials(scenario, force, rid):
    run, http, reads = scenario
    http.replies.append(github("v1"))
    result = run(force=force, rid=rid)
    assert reads == []
    assert http.hosts == ["api.github.com"]
    assert result.outcome is UpdateOutcome.CURRENT


@pytest.mark.parametrize(
    "reply",
    [response(mirror("v9", code=7004), 403), b"<html>", {"code": 0, "data": None}],
)
def test_check_fallback_uses_github_latest(scenario, reply):
    run, http, _ = scenario
    http.replies.extend([reply, github("v3")])
    result = run()
    assert result.outcome is UpdateOutcome.AVAILABLE
    assert (result.version, result.release_note) == ("v3", "github")
    assert http.hosts == ["mirrorchyan.com", "api.github.com"]
    assert http.paths[-1].endswith("/releases/latest")


def test_download_without_cdk_starts_on_github(scenario):
    run, http, _ = scenario
    http.replies.append(github("v1"))
    result = run(UpdateSource.MANUAL, cdk="")
    assert http.hosts == ["api.github.com"]
    assert result.outcome is UpdateOutcome.CURRENT


def test_reset_rejects_incremental_and_locks_tag(scenario):
    run, http, _ = scenario
    http.replies.extend(
        [mirror("v1", content=package(), update_type="incremental"), response({}, 404)]
    )
    result = run(UpdateSource.RESET)
    assert http.calls[0][2]["current_version"] == [""]
    assert http.paths == [
        "/api/resources/demo/latest",
        "/repos/test/demo/releases/tags/v1",
    ]
    assert result.outcome is UpdateOutcome.FAILED


def test_corrupt_download_keeps_trusted_tag(scenario, tmp_path):
    run, http, _ = scenario
    http.replies.extend([mirror(content=b"broken"), b"broken", response({}, 404)])
    result = run(UpdateSource.MANUAL)
    assert result.outcome is UpdateOutcome.FAILED
    assert http.hosts == ["mirrorchyan.com", "cdn.invalid", "api.github.com"]
    assert http.paths[-1].endswith("/releases/tags/v2")
    assert not list((tmp_path / "update/staging").glob("*"))


def test_failed_download_explains_both_origins_without_exposing_links(scenario):
    run, http, _ = scenario
    http.replies.extend(
        [
            mirror(content=package(), url="https://cdn.invalid/download?token=secret"),
            response({"code": 8009, "msg": "secret"}, 403),
            response({}, 404),
        ]
    )
    result = run(UpdateSource.MANUAL)
    assert result.outcome == UpdateOutcome.FAILED
    mirror_error, github_error = result.message.splitlines()
    assert "8009" in mirror_error
    assert "GitHub" in github_error and "v2" in github_error and "404" in github_error
    assert "secret" not in repr(result)
