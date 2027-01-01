"""Full HTTP-to-installation paths, using real archives and no external network."""

import errno
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
import requests
from update_http import (
    OfflineHttp,
    github,
    mirror,
    package,
    require_pending_update,
    response,
)

from app.update import engine
from app.update.engine import update
from app.update.models import (
    CdkState,
    Origin,
    Problem,
    UpdateKind,
    UpdateOutcome,
    UpdateQuery,
    UpdateRequest,
    UpdateSource,
    UpdateTarget,
)
from app.utils.local_update import pending_update, stage_local_update_package


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = UpdateTarget(
        uuid4().hex,
        UpdateSource.MANUAL,
        UpdateKind.PROJECT,
        "A",
        "demo",
        tmp_path,
        "demo",
        "v1",
    )
    query = UpdateQuery("demo", "test/demo", os="win", arch="x86_64")
    return UpdateRequest(
        target, query, cdk="dummy-cdk", token="dummy-token"
    ), OfflineHttp(monkeypatch)


def broken_stream():
    result = response(b"bad and incomplete")

    assert isinstance(result, requests.Response)

    def stream(chunk_size=1, decode_unicode=False):
        yield b"bad"
        raise requests.exceptions.ChunkedEncodingError("https://cdn.invalid?sig=secret")

    result.iter_content = Mock(side_effect=stream)
    return result


def old_package():
    path = Path("old.zip")
    path.write_bytes(package(**{"MFW.exe": "old"}))
    stage_local_update_package(path, version="v0")
    return pending_update()


def check_pair(origin, mode, content, version="v2"):
    pending = require_pending_update()
    assert pending.package.read_bytes() == content
    assert pending.metadata["package_name"] == pending.package.name
    assert (pending.metadata["source"], pending.metadata["mode"]) == (origin, mode)
    assert pending.metadata["version"] == version
    assert pending.metadata["attempts"] == 0
    assert not list(Path("update/staging").glob("*"))


@pytest.mark.parametrize(
    "source", [UpdateSource.MANUAL, UpdateSource.STARTUP, UpdateSource.RESET]
)
@pytest.mark.parametrize("mode", ["force", "no_rid", "no_cdk"])
def test_direct_github_does_not_consult_mirror(setup, source, mode):
    request, http = setup
    query = replace(
        request.query,
        force_github=mode == "force",
        rid="" if mode == "no_rid" else "demo",
    )
    request = replace(
        request,
        query=query,
        target=replace(request.target, source=source),
        cdk="" if mode == "no_cdk" else request.cdk,
    )
    data = package()
    http.replies.extend([github("v2", "demo.zip"), data])
    result = update(request)
    assert result.outcome == UpdateOutcome.RESTART
    assert result.origin == Origin.GITHUB
    assert http.hosts == ["api.github.com", "github.com"]
    assert request.token not in repr(http.calls[-1])
    assert request.cdk == "" or request.cdk not in repr(http.calls)
    check_pair("github", "full", data)


@pytest.mark.parametrize(
    "prior", [mirror("v1"), mirror("v2"), requests.Timeout(), mirror("v0")]
)
def test_check_is_never_a_download_plan(setup, prior):
    request, http = setup
    before = replace(request, target=replace(request.target, source=UpdateSource.CHECK))
    http.replies.append(prior)
    if isinstance(prior, Exception):
        http.replies.append(github("v1"))
    engine.check(before)
    previous = len(http.calls)
    data = package()
    http.replies.extend([mirror("v3", content=data), data])
    result = update(replace(request, cdk="new"))
    assert result.version == "v3"
    assert http.hosts[previous:] == ["mirrorchyan.com", "cdn.invalid"]
    assert http.calls[previous][2]["cdk"] == ["new"]
    check_pair("mirror", "full", data, "v3")


@pytest.mark.parametrize("after", ["", "other", "dummy-cdk"])
def test_only_second_url_can_be_used_after_check(setup, after):
    request, http = setup
    data = package()
    http.replies.append(mirror(content=data, url="https://cdn.invalid/A"))
    result = engine.check(
        replace(request, target=replace(request.target, source=UpdateSource.CHECK))
    )
    assert "cdn.invalid" not in repr(result)
    http.replies.extend(
        [
            mirror(content=data, url="https://cdn.invalid/B")
            if after
            else github("v2", "demo.zip"),
            data,
        ]
    )
    assert update(replace(request, cdk=after)).outcome == UpdateOutcome.RESTART
    if after:
        assert http.paths == [
            "/api/resources/demo/latest",
            "/api/resources/demo/latest",
            "/B",
        ]
    else:
        assert http.hosts == ["mirrorchyan.com", "api.github.com", "github.com"]


def test_check_and_install_requests_cannot_be_interchanged(setup):
    request, http = setup
    with pytest.raises(ValueError):
        engine.check(request)
    with pytest.raises(ValueError):
        update(
            replace(request, target=replace(request.target, source=UpdateSource.CHECK))
        )
    assert not http.calls and not Path("update").exists()


@pytest.mark.parametrize("kind", ["full", "incremental"])
def test_renamed_executable_must_not_restart_a_stale_binary(setup, kind):
    request, http = setup
    request = replace(request, renamed_executable=True)
    data = package()
    http.replies.append(mirror(content=data, update_type=kind))
    if kind == "incremental":
        http.replies.append(github("v2", "demo.zip"))
    http.replies.append(data)
    result = update(request)
    assert result.outcome == UpdateOutcome.RESTART
    assert http.calls[0][2]["current_version"] == [""]
    if kind == "incremental":
        assert http.paths[1] == "/repos/test/demo/releases/tags/v2"
        assert "cdn.invalid" not in http.hosts
    check_pair("mirror" if kind == "full" else "github", "full", data)


@pytest.mark.parametrize(
    "fault",
    [
        "missing_url",
        "403",
        "timeout",
        "partial",
        "bad_length",
        "html",
        "broken_zip",
        "missing_checksum",
        "checksum",
        "test_cdk",
        "quota",
    ],
)
def test_download_failure_cleans_staging_then_retries_exact_tag(setup, fault, caplog):
    request, http = setup
    old_package()
    data = package()
    content = {"html": b"<html>", "broken_zip": b"broken"}.get(fault, data)
    metadata = mirror(content=content, update_type="incremental")
    http.replies.append(metadata)
    if fault == "missing_url":
        metadata["data"].pop("url")
    elif fault == "missing_checksum":
        metadata["data"].pop("sha256")
    else:
        if fault == "checksum":
            metadata["data"]["sha256"] = "0" * 64
        if fault == "bad_length":
            metadata["data"]["filesize"] += 1
        http.replies.append(
            {
                "403": response(b"", 403),
                "timeout": requests.Timeout("sig=secret"),
                "partial": broken_stream(),
                "test_cdk": response({"code": 8009}, 403),
                "quota": response({"code": 7003}, 200),
            }.get(fault, content)
        )

    def fallback():
        assert not list(Path("update/staging").glob("*"))
        assert require_pending_update().metadata["version"] == "v0"
        return github("v2", "demo.zip")

    http.replies.extend([fallback, data])
    events = []
    result = update(request, progress=events.append)
    assert result.outcome == UpdateOutcome.RESTART
    assert result.origin == Origin.GITHUB
    assert len(result.failures) == 1
    assert result.failures[0].origin == Origin.MIRROR
    if fault == "test_cdk":
        assert result.failures[0].code == 8009
    if fault == "quota":
        assert result.cdk_status is not None
        assert result.cdk_status.state == CdkState.QUOTA
    assert repr(result).find("secret") == -1 and "sig=secret" not in caplog.text
    assert http.paths[-2:] == [
        "/repos/test/demo/releases/tags/v2",
        "/test/demo/releases/download/v2/demo.zip",
    ]
    assert "cdk" not in repr(http.calls[-2:])
    assert not any("Range" in item[3] for item in http.calls)
    assert {event.target for event in events} == {request.target}
    assert events[0].attempt == 1 and events[-1].attempt == 2
    reset = next(e for e in events if e.attempt == 2)
    assert reset.received == reset.total == 0 and reset.origin == Origin.GITHUB
    check_pair("github", "full", data)


@pytest.mark.parametrize(
    "failure",
    [response({}, 404), github("v3", "demo.zip"), github("v2", "demo-linux-arm64.zip")],
)
def test_no_latest_when_pinned_tag_unavailable(setup, failure):
    request, http = setup
    before = old_package()
    http.replies.extend([mirror("v2"), failure])
    result = update(request)
    assert result.outcome == UpdateOutcome.FAILED
    assert len(result.failures) == 2 and result.failures[-1].version == "v2"
    assert http.paths == [
        "/api/resources/demo/latest",
        "/repos/test/demo/releases/tags/v2",
    ]
    assert pending_update() == before


@pytest.mark.parametrize(
    "bad",
    [
        requests.Timeout(),
        response(mirror("v9", code=7001), 403),
        response(mirror("v9"), 500),
    ],
)
def test_no_trusted_version_uses_latest(setup, bad):
    request, http = setup
    data = package()
    http.replies.extend([bad, github("v3", "demo.zip"), data])
    result = update(request)
    assert result.version == "v3" and result.origin == Origin.GITHUB
    if result.failures[0].code == 7001:
        assert result.cdk_status is not None
        assert result.cdk_status.state == CdkState.EXPIRED
    assert http.paths[1].endswith("/releases/latest")
    check_pair("github", "full", data, "v3")


@pytest.mark.parametrize("kind", [None, "unknown", "pack", "incremental", "full"])
def test_only_an_explicit_full_package_can_reset_same_version(setup, kind):
    request, http = setup
    request = replace(
        request, target=replace(request.target, source=UpdateSource.RESET)
    )
    data = package()
    payload = mirror("v1", content=data, update_type=kind)
    if kind is None:
        payload["data"].pop("update_type")
    http.replies.append(payload)
    if kind != "full":
        http.replies.append(github("v1", "demo.zip"))
    http.replies.append(data)
    assert update(request).outcome == UpdateOutcome.RESTART
    assert request.target.version == "v1"
    assert http.calls[0][2]["current_version"] == [""]
    if kind != "full":
        assert http.paths[1].endswith("/releases/tags/v1")
    check_pair("mirror" if kind == "full" else "github", "full", data, "v1")


@pytest.mark.parametrize("kind,mode", [("full", "full"), ("incremental", "hotfix")])
def test_mirror_handoff_uses_actual_package_type(setup, kind, mode):
    request, http = setup
    files = {
        "changes.json": json.dumps({"modified": ["MFW.exe"], "deleted": []}),
        "MFW.exe": "new",
    }
    data = package(**files) if kind == "incremental" else package()
    http.replies.extend([mirror(content=data, update_type=kind), data])
    result = update(request)
    assert result.outcome == UpdateOutcome.RESTART
    assert http.calls[0][2]["current_version"] == ["v1"]
    assert http.hosts == ["mirrorchyan.com", "cdn.invalid"]
    check_pair("mirror", mode, data)


@pytest.mark.parametrize("case", ["disk", "cancel", "install"])
def test_local_failure_or_cancellation_is_terminal(setup, case, monkeypatch):
    request, http = setup
    before = old_package()
    data = package()
    http.replies.extend([mirror(content=data), data])
    cancelled = False

    def report(event):
        nonlocal cancelled
        if case == "cancel" and event.received:
            cancelled = True

    def fail(*_, **__):
        raise OSError(errno.ENOSPC, "disk full")

    if case == "disk":
        original = Path.open

        def open_file(path, *args, **kwargs):
            if path.name == "incoming":
                fail()
            return original(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", open_file)
    elif case == "install":
        monkeypatch.setattr(engine, "handoff", fail)
    result = update(request, progress=report, cancelled=lambda: cancelled)
    if case == "cancel":
        assert result.outcome == UpdateOutcome.CANCELLED
    else:
        assert result.outcome == UpdateOutcome.FAILED
        assert result.failures[-1].problem == Problem.DISK
        assert result.failures[-1].errno == errno.ENOSPC
    assert pending_update() == before
    assert http.hosts == ["mirrorchyan.com", "cdn.invalid"]
    assert not list(Path("update/staging").glob("*"))


def test_no_available_origin_and_drop(setup, tmp_path):
    request, http = setup
    request = replace(request, cdk="", query=replace(request.query, repository=""))
    assert update(request).failures[0].problem == Problem.NO_CREDENTIAL_OR_REPOSITORY
    path = tmp_path / "local.zip"
    data = package()
    path.write_bytes(data)
    drop = replace(
        request,
        target=replace(request.target, source=UpdateSource.DROP),
        local_package=path,
    )
    assert update(drop).outcome == UpdateOutcome.RESTART
    check_pair("local", "full", data, "")
    assert not http.calls


@pytest.mark.parametrize("proxy", ["", "http://web:8080", "socks5://socket:1080"])
def test_proxy_and_headers_follow_the_origin_at_each_step(setup, proxy):
    request, http = setup
    data = package()
    http.replies.extend(
        [mirror(content=data), requests.Timeout(), github("v2", "demo.zip"), data]
    )
    result = update(replace(request, proxy=proxy))
    assert result.outcome == UpdateOutcome.RESTART
    for host, _, params, headers, options in http.calls:
        assert ("Authorization" in headers) == (host == "api.github.com")
        assert ("cdk" in params) == (host == "mirrorchyan.com")
        if proxy:
            assert (options["proxies"].get("https") == proxy) == host.endswith(
                "github.com"
            )
        assert options["timeout"]
