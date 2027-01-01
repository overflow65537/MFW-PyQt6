"""Metadata checks must never leak or retain authenticated download information."""

from dataclasses import replace
from uuid import uuid4

import pytest
import requests
from update_http import OfflineHttp, github, mirror, package, response

from app.update.engine import check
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
from app.utils.network_errors import NetworkErrorCategory


@pytest.fixture
def metadata(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    request = UpdateRequest(
        UpdateTarget(
            uuid4().hex,
            UpdateSource.CHECK,
            UpdateKind.BUNDLE,
            "A",
            "demo",
            tmp_path,
            "demo",
            "v1",
        ),
        UpdateQuery("demo", "test/demo", False, "beta", "win", "x86_64", True, 42),
        cdk="fixture key+&",
        token="private-token",
        proxy="http://user:auth@127.0.0.1:8123",
    )
    return request, OfflineHttp(monkeypatch)


@pytest.mark.parametrize(
    "version,current",
    [
        ("v2", False),
        ("v1", True),
        ("1.0.0", True),
        ("v0.9", True),
        ("custom-build", False),
    ],
)
@pytest.mark.parametrize("with_link", (True, False))
def test_check_with_cdk_discards_links(
    metadata, version, current, with_link, caplog, tmp_path
):
    request, http = metadata
    http.replies.append(
        mirror(
            version,
            content=package() if with_link else None,
            cdk_expired_time=2000000000,
        )
    )
    result = check(request)
    assert result.outcome == (
        UpdateOutcome.CURRENT if current else UpdateOutcome.AVAILABLE
    )
    assert result.origin == Origin.MIRROR
    assert (result.version, result.release_note) == (version, "mirror")
    assert result.cdk_status is not None
    assert result.cdk_status.state == CdkState.VALID
    assert result.cdk_status.expires == 2000000000
    assert len(http.calls) == 1
    host, path, params, headers, options = http.calls[0]
    assert (host, path) == ("mirrorchyan.com", "/api/resources/demo/latest")
    assert params == {
        "cdk": [request.cdk],
        "current_version": ["v1"],
        "arch": ["x86_64"],
        "os": ["win"],
        "channel": ["beta"],
        "user_agent": ["MFW_PyQt6"],
    }
    assert "Authorization" not in headers
    assert options["proxies"].get("https") != request.proxy
    assert not list(tmp_path.iterdir())
    for value in ("cdn.invalid", request.cdk, request.token, request.proxy):
        assert value not in repr(result) + repr(request) + caplog.text


@pytest.mark.parametrize(
    "code,state",
    [
        (7001, CdkState.EXPIRED),
        (7002, CdkState.INVALID),
        (7003, CdkState.QUOTA),
        (7004, CdkState.MISMATCH),
        (7005, CdkState.BLOCKED),
    ],
)
@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"data": None},
        {"data": {}},
        {"data": {"version_name": "v1", "url": "https://cdn.invalid/secret"}},
    ],
)
@pytest.mark.parametrize(
    "github_reply,outcome",
    [
        (github(), UpdateOutcome.AVAILABLE),
        (github("v1"), UpdateOutcome.CURRENT),
        (response({}, 503), UpdateOutcome.FAILED),
    ],
)
def test_rejected_cdk_survives_every_fallback(
    metadata, code, state, fields, github_reply, outcome
):
    request, http = metadata
    http.replies.extend([response({"code": code, **fields}, 403), github_reply])
    result = check(request)
    assert result.cdk_status is not None
    assert result.cdk_status.state == state
    assert (
        result.cdk_status.rid,
        result.cdk_status.revision,
        result.cdk_status.code,
    ) == ("demo", 42, code)
    assert result.outcome == outcome
    assert result.failures[0].code == code
    assert http.paths == [
        "/api/resources/demo/latest",
        "/repos/test/demo/releases/latest",
    ]
    _, _, query, headers, options = http.calls[-1]
    assert not query and request.cdk not in repr(headers)
    assert headers["Authorization"] == "token private-token"
    assert options["proxies"]["https"] == request.proxy
    assert "cdn.invalid" not in repr(result)


@pytest.mark.parametrize(
    "bad",
    [
        requests.Timeout("https://cdn.invalid/?cdk=secret"),
        response(mirror(), 503),
        response(b"bad", 502),
        b"<html>",
        [],
        {},
        {"code": False, "data": {"version_name": "v5"}},
        {"code": 0, "data": None},
        mirror("  "),
        mirror(None),
        mirror("../../main"),
        mirror(1),
        mirror(code=8100),
    ],
)
def test_bad_metadata_is_not_a_cdk_rejection(metadata, bad, caplog):
    request, http = metadata
    http.replies.extend([bad, github("v3")])
    result = check(request)
    assert result.version == "v3"
    assert result.cdk_status is not None
    assert result.cdk_status.state == CdkState.UNKNOWN
    assert len(result.failures) == 1
    assert "secret" not in repr(result) + caplog.text


@pytest.mark.parametrize("unreadable", (True, False))
def test_without_key_still_checks_mirror(metadata, unreadable):
    request, http = metadata
    http.replies.append(mirror())
    result = check(replace(request, cdk="", cdk_unreadable=unreadable))
    assert result.outcome == UpdateOutcome.AVAILABLE
    assert result.cdk_status is not None
    assert result.cdk_status.state == (
        CdkState.UNREADABLE if unreadable else CdkState.UNSET
    )
    assert http.hosts == ["mirrorchyan.com"]
    assert http.calls[0][2]["cdk"] == [""]


def test_no_repository_only_fails_when_needed(metadata):
    request, http = metadata
    request = replace(request, query=replace(request.query, repository=""))
    http.replies.extend([mirror(), mirror(code=7004)])
    assert check(request).outcome == UpdateOutcome.AVAILABLE
    failed = check(request)
    assert failed.outcome == UpdateOutcome.FAILED
    assert failed.cdk_status is not None
    assert failed.cdk_status.state == CdkState.MISMATCH
    assert failed.failures[-1].problem == Problem.NO_REPOSITORY
    result = check(replace(request, query=replace(request.query, force_github=True)))
    assert result.outcome == UpdateOutcome.FAILED
    assert result.cdk_status is None
    assert http.hosts == ["mirrorchyan.com"] * 2


@pytest.mark.parametrize(
    "reply", [response({}, 403), response({}, 429), {"name": "no tag"}, [], b"not-json"]
)
def test_github_rejection_is_terminal(metadata, reply):
    request, http = metadata
    http.replies.append(reply)
    result = check(replace(request, query=replace(request.query, force_github=True)))
    assert result.outcome == UpdateOutcome.FAILED
    assert http.hosts == ["api.github.com"]
    if isinstance(reply, requests.Response):
        assert result.failures[0].category == NetworkErrorCategory.RATE_LIMIT


def test_previous_cdk_rejection_does_not_prevent_another_attempt(metadata):
    request, http = metadata
    http.replies.extend([mirror(code=7003), github(), mirror(content=package())])
    first = check(request).cdk_status
    assert first is not None and first.state == CdkState.QUOTA
    second = check(request).cdk_status
    assert second is not None and second.state == CdkState.VALID
    assert http.calls[0][2]["cdk"] == http.calls[2][2]["cdk"]


def test_cancelled_check_cannot_fallback(metadata):
    request, http = metadata
    http.replies.append(mirror(code=7004))
    assert (
        check(request, cancelled=lambda: bool(http.calls)).outcome
        == UpdateOutcome.CANCELLED
    )
    assert http.hosts == ["mirrorchyan.com"]
