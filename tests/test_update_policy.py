"""The routing table is independent of network I/O and desktop execution."""

from dataclasses import FrozenInstanceError, replace
from uuid import uuid4

import pytest
from cryptography.fernet import InvalidToken

from app.common.config import cfg
from app.desktop.update_request import crypto_manager, prepare_request
from app.update.models import (
    Origin,
    UpdateKind,
    UpdateQuery,
    UpdateRequest,
    UpdateSource,
    UpdateTarget,
)
from app.update.policy import check_origins, download_origins, repository_name


@pytest.fixture
def target(tmp_path):
    return UpdateTarget(
        uuid4().hex,
        UpdateSource.MANUAL,
        UpdateKind.PROJECT,
        "cfg",
        "demo",
        tmp_path,
        "demo",
        "v1",
    )


@pytest.mark.parametrize("rid", ("", "  ", "demo"))
@pytest.mark.parametrize("force", (False, True))
@pytest.mark.parametrize("cdk", ("", "  ", "dummy"))
@pytest.mark.parametrize("repo", ("", "test/demo"))
def test_origin_matrix(target, rid, force, cdk, repo):
    query = UpdateQuery(rid=rid, repository=repo, force_github=force)
    request = UpdateRequest(target, query, cdk=cdk)
    github = (Origin.GITHUB,) if repo else ()
    mirror = (Origin.MIRROR,) if not force and rid.strip() else ()
    assert check_origins(query) == mirror + github
    assert download_origins(request) == (mirror if cdk.strip() else ()) + github
    dropped = replace(request, target=replace(target, source=UpdateSource.DROP))
    assert download_origins(dropped) == ()


@pytest.mark.parametrize(
    "address,expected",
    [
        ("https://github.com/test/demo.git", "test/demo"),
        ("https://github.com/test/demo/", "test/demo"),
        ("test/demo", "test/demo"),
        ("https://fake.invalid/test/demo", ""),
        ("https://github.com/test", ""),
        ("https://user:secret@github.com/test/demo", ""),
        ("test/..", ""),
        ("https://github.com/test/demo/releases", "test/demo"),
        ("https://github.com/test/demo/releases/latest", "test/demo"),
        ("https://github.com/test/demo/releases/tag/v1", "test/demo"),
        ("https://github.com/test/demo/tree/main", "test/demo"),
        ("https://github.com/test/demo/../other", ""),
        ("https://github.com/test/demo/tree/../other", ""),
        ("test/demo/extra", ""),
    ],
)
def test_repository(address, expected):
    assert repository_name(address) == expected


@pytest.mark.parametrize("kind", [UpdateKind.PROJECT, UpdateKind.APPLICATION])
@pytest.mark.parametrize(
    "name, packed, full",
    [("MFW.exe", True, False), ("Demo.exe", True, True), ("main.py", False, False)],
)
def test_packaged_renamed_executable_requests_a_full_tree(
    target, monkeypatch, kind, name, packed, full
):
    monkeypatch.setattr("app.desktop.update_request.is_packed", lambda: packed)
    monkeypatch.setattr(
        "app.desktop.update_request.resolve_install_anchor",
        lambda: target.directory / name,
    )
    monkeypatch.setattr("app.desktop.update_request.sys.platform", "win32")
    monkeypatch.setattr(cfg, "get", lambda key: "dummy" if key is cfg.Mcdk else "")
    monkeypatch.setattr(crypto_manager, "decrypt_payload", lambda _: b"fixture")
    request = prepare_request(replace(target, kind=kind), {"mirrorchyan_rid": "demo"})
    assert request.needs_full_tree is full
    assert download_origins(request)[0] == Origin.MIRROR


@pytest.mark.parametrize("source", tuple(UpdateSource))
@pytest.mark.parametrize("kind", tuple(UpdateKind))
def test_force_github_and_drop_never_touch_cdk(target, monkeypatch, source, kind):
    def read(key):
        assert source != UpdateSource.DROP
        assert key is not cfg.Mcdk
        return key is cfg.force_github

    monkeypatch.setattr(cfg, "get", read)
    request = prepare_request(
        replace(target, source=source, kind=kind), {"mirrorchyan_rid": "demo"}
    )
    assert not request.cdk
    assert Origin.MIRROR not in check_origins(request.query)
    assert Origin.MIRROR not in download_origins(request)


@pytest.mark.parametrize("mode,scheme", [(0, "http"), (1, "socks5"), (2, "")])
def test_frozen_settings_and_unreadable_credential(target, monkeypatch, mode, scheme):
    def read(key):
        if key is cfg.proxy:
            return mode
        if key is cfg.http_proxy:
            return "web:8080"
        if key is cfg.socks5_proxy:
            return "socket:1080"
        if key is cfg.resource_update_channel:
            return 1
        if key is cfg.Mcdk:
            return "ciphertext"
        return ""

    def invalid(_):
        raise InvalidToken

    monkeypatch.setattr(cfg, "get", read)
    monkeypatch.setattr(crypto_manager, "decrypt_payload", invalid)
    interface = {
        "mirrorchyan_rid": " demo ",
        "github": " ",
        "url": "https://github.com/test/demo",
        "resource": [{"path": ["res"]}],
        "controller": [{"attach_resource_path": "extra"}],
    }
    request = prepare_request(target, interface, revision=4)
    interface["resource"][0]["path"].clear()
    assert request.query.channel == "beta"
    assert request.query.rid == "demo"
    assert request.query.repository == "test/demo"
    assert request.query.revision == 4
    assert request.cdk_unreadable
    assert request.resource_paths == ("res", "extra")
    assert (
        request.proxy
        == {"http": "http://web:8080", "socks5": "socks5://socket:1080", "": ""}[scheme]
    )
    assert check_origins(request.query) == (Origin.MIRROR, Origin.GITHUB)
    assert download_origins(request) == (Origin.GITHUB,)
    assert "secret" not in repr(
        replace(request, cdk="secret", token="secret", proxy="secret")
    )
    with pytest.raises(FrozenInstanceError):
        setattr(request.query, "rid", "other")
