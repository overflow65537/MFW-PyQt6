"""The boundary between remote archive validation and local commit/rollback."""

import io
import json
import tarfile
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from update_http import (
    OfflineHttp,
    github,
    mirror,
    package,
    require_pending_update,
    response,
)

from app.core.config.locks import bundle_lock
from app.update import hotfix
from app.update.archives import validate_staged_archive
from app.update.engine import update
from app.update.models import (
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
def operation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "demo"
    (bundle / "res/pipeline").mkdir(parents=True)
    (bundle / "res/pipeline/old").write_text("old")
    (bundle / "interface.json").write_text('{"name":"demo","version":"v1"}')
    target = UpdateTarget(
        uuid4().hex,
        UpdateSource.MANUAL,
        UpdateKind.BUNDLE,
        "A",
        "demo",
        bundle,
        "demo",
        "v1",
    )
    request = UpdateRequest(
        target,
        UpdateQuery("demo", "test/demo", os="win", arch="x86_64"),
        ("res",),
        cdk="fixture",
    )
    waiting = tmp_path / "waiting.zip"
    waiting.write_bytes(package(**{"MFW.exe": "waiting"}))
    stage_local_update_package(waiting, version="v0")
    return request, OfflineHttp(monkeypatch)


def bundle_files():
    return {
        "repo-v2/assets/interface.json": b'{"name":"demo","version":"dev"}',
        "repo-v2/assets/res/pipeline/new": b"new",
        "repo-v2/agent/main.py": b"pass",
        "repo-v2/ignore": b"unrelated",
    }


def tar_package(files):
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w:gz") as archive:
        for name, data in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))
    return result.getvalue()


def assert_installed(request):
    bundle = request.target.directory
    assert json.loads((bundle / "interface.json").read_text())["version"] == "v2"
    assert (bundle / "agent/main.py").read_bytes() == b"pass"
    assert (bundle / "res/pipeline/new").read_bytes() == b"new"
    assert not (bundle / "res/pipeline/old").exists()
    assert not (bundle / "ignore").exists()
    assert require_pending_update().metadata["version"] == "v0"


@pytest.mark.parametrize(
    "invalid",
    [
        {"readme": "only"},
        {"interface.json": "not json"},
        {"interface.json": "[]"},
        {"interface.json": '{"name":"demo"}', "../outside": "bad"},
        {"interface.json": '{"name":"demo"}', r"agent\..\other": "bad"},
        {"interface.json": '{"name":"demo"}', "C:/outside": "bad"},
        {"interface.json": '{"name":"demo"}', "agent": "bad", "agent/file": "bad"},
        {
            "interface.json": '{"resource":[{"path":["res"]}]}',
            "res/default_pipeline.json": "{}",
            "res/default_pipeline.jsonc": "{}",
        },
    ],
)
def test_bad_mirror_bundle_can_fallback_before_commit(operation, invalid):
    request, http = operation
    broken = package(**invalid)
    original = (request.target.directory / "interface.json").read_bytes()

    def fallback():
        assert (request.target.directory / "interface.json").read_bytes() == original
        assert not list(Path("update/staging").glob("*"))
        return github()

    http.replies.extend(
        [mirror(content=broken), broken, fallback, package(**bundle_files())]
    )
    result = update(request)
    assert result.outcome == UpdateOutcome.APPLIED and result.origin == Origin.GITHUB
    assert result.failures[0].problem == Problem.BAD_ARCHIVE
    assert http.paths[-2:] == [
        "/repos/test/demo/releases/tags/v2",
        "/repos/test/demo/zipball/v2",
    ]
    assert http.calls[0][2]["current_version"] == [""]
    assert not Path("outside").exists()
    assert_installed(request)


@pytest.mark.parametrize("source", ["mirror", "github"])
def test_actual_tar_bundle(operation, source):
    request, http = operation
    data = tar_package(bundle_files())
    if source == "github":
        request = replace(
            request, query=replace(request.query, multiplatform=True), cdk=""
        )
        http.replies.append(github("v2", "demo-win-x64.tgz"))
    else:
        http.replies.append(mirror(content=data))
    http.replies.append(data)
    result = update(request)
    assert result.outcome == UpdateOutcome.APPLIED
    assert result.origin is not None
    assert result.origin.value == source
    assert_installed(request)


@pytest.mark.parametrize("broken_controller", [False, True])
def test_hotfix_syncs_only_declared_defaults_and_restores_all_layers(
    operation, broken_controller
):
    request, http = operation
    bundle = request.target.directory
    request = replace(request, resource_paths=("res", "retired", "device"))
    keep = {
        "res/custom.json": "mine",
        "res/image/default_pipeline.json": "nested",
        "unmanaged/default_pipeline.jsonc": "mine",
        "retired/keep": "mine",
        "unpacked/pipeline/user.json": "{}",
        "unpacked/default_pipeline.json": "{}",
    }
    previous = {
        "res/default_pipeline.jsonc": "obsolete",
        "res/default_pipeline.json": "obsolete",
        "retired/default_pipeline.json": "obsolete",
        "device/default_pipeline.json": "obsolete",
        "language/default_pipeline.json": "obsolete",
        **keep,
    }
    for name, content in previous.items():
        path = bundle / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def snapshot():
        return {
            p.relative_to(bundle): p.read_bytes()
            for p in bundle.rglob("*")
            if p.is_file()
        }

    before = snapshot()
    candidate = {
        "name": "demo",
        "resource": [
            {"name": "main", "path": "{PROJECT_DIR}/res"},
            {"name": "en", "path": ["./res", "language", "new"]},
        ],
        "controller": [
            {"name": "phone", "attach_resource_path": ["device", "unpacked"]},
        ],
    }
    defaults = {
        "res/default_pipeline.json": '{"Default": {"timeout": 5000}}',
        "language/default_pipeline.jsonc": "// changed suffix\n{}",
        "new/default_pipeline.json": "{}",
    }
    payload = package(
        **{
            "interface.jsonc": json.dumps(candidate),
            "res/pipeline/new.json": '{"Entry": {}}',
            "language/pipeline/language.json": '{"Lang": {}}',
            "new/pipeline/new.json": '{"New": {}}',
            "device/pipeline/action.json": (
                '{"Action": {"next": ["Missing"]}}'
                if broken_controller
                else '{"Action": {}}'
            ),
            **defaults,
        }
    )
    http.replies.extend([mirror(content=payload), payload])
    result = update(request)
    assert http.hosts == ["mirrorchyan.com", "cdn.invalid"]
    assert require_pending_update().metadata["version"] == "v0"
    if broken_controller:
        assert result.outcome == UpdateOutcome.FAILED and not result.version
        assert result.failures[-1].problem == Problem.RESOURCE_LOAD
        assert snapshot() == before and not (bundle / "new").exists()
    else:
        assert result.outcome == UpdateOutcome.APPLIED
        assert json.loads((bundle / "interface.jsonc").read_text())["version"] == "v2"
        assert not (bundle / "interface.json").exists()
        for name, content in {**defaults, **keep}.items():
            assert (bundle / name).read_text() == content
        for name in previous.keys() - defaults.keys() - keep.keys():
            assert not (bundle / name).exists()


@pytest.mark.parametrize("conflict", ["both", "file_as_dir", "dir_as_file", "escape"])
def test_default_conflict_leaves_local_data_intact(operation, conflict):
    request, http = operation
    bundle = request.target.directory
    target = bundle / "res/default_pipeline.json"
    if conflict == "dir_as_file":
        target.mkdir()
        target /= "user"
    target.write_text("keep")
    outside = bundle.parent / "external/default_pipeline.json"
    outside.parent.mkdir()
    outside.write_text("keep")
    files = bundle_files()
    if conflict == "escape":
        files["repo-v2/assets/interface.json"] = (
            b'{"resource":[{"path":["../external"]}]}'
        )
    elif conflict == "file_as_dir":
        files["repo-v2/assets/res/default_pipeline.json/child"] = b"bad"
    else:
        files["repo-v2/assets/res/default_pipeline.json"] = b"{}"
        if conflict == "both":
            files["repo-v2/assets/res/default_pipeline.jsonc"] = b"{}"
    http.replies.extend([github(), package(**files)])
    assert update(replace(request, cdk="")).outcome == UpdateOutcome.FAILED
    assert target.read_text() == outside.read_text() == "keep"
    assert (bundle / "res/pipeline/old").read_text() == "old"
    assert json.loads((bundle / "interface.json").read_text())["version"] == "v1"


@pytest.mark.parametrize("kind", ["busy", "sync", "cancel_after_write"])
def test_failure_after_lock_is_never_a_source_error(operation, monkeypatch, kind):
    request, http = operation
    data = package(**bundle_files())
    http.replies.extend([mirror(content=data), data])
    stopped = False
    sync = hotfix.sync_interface_after_hotfix

    def callback(*args):
        nonlocal stopped
        if kind == "cancel_after_write":
            stopped = True
            return sync(*args)
        return False

    monkeypatch.setattr(hotfix, "sync_interface_after_hotfix", callback)
    if kind == "busy":
        with bundle_lock(request.target.directory):
            result = update(request)
    else:
        result = update(request, cancelled=lambda: stopped)
    assert http.hosts == ["mirrorchyan.com", "cdn.invalid"]
    if kind == "cancel_after_write":
        assert result.outcome == UpdateOutcome.APPLIED
        assert_installed(request)
    else:
        assert result.outcome == UpdateOutcome.FAILED
        assert result.failures[-1].problem == (
            Problem.BUSY if kind == "busy" else Problem.INSTALL
        )
        assert (request.target.directory / "res/pipeline/old").read_text() == "old"
        assert not (request.target.directory / "agent").exists()


@pytest.mark.parametrize(
    "flag_source", ["new", "legacy", "mismatch", "missing", "reset"]
)
def test_project_git_source_requires_a_matched_flag(operation, flag_source):
    request, http = operation
    target = replace(
        request.target,
        kind=UpdateKind.PROJECT,
        source=UpdateSource.RESET if flag_source == "reset" else UpdateSource.MANUAL,
    )
    request = replace(request, target=target, cdk="")
    (target.directory / "update_flag.txt").write_text("1")
    hot = flag_source in {"new", "legacy"}
    http.replies.append(github() if hot else github("v2", "demo.zip"))
    if flag_source == "new":
        http.replies.append({"update_flag": "1"})
    elif flag_source == "legacy":
        http.replies.extend([response({}, 404), b"1"])
    elif flag_source == "mismatch":
        http.replies.append({"update_flag": "2"})
    elif flag_source == "missing":
        http.replies.extend([response({}, 404), response({}, 404)])
    http.replies.append(package(**bundle_files()) if hot else package())
    result = update(request)
    if hot:
        assert result.outcome == UpdateOutcome.APPLIED
        assert http.paths[-1].endswith("/zipball/v2")
        assert_installed(request)
    else:
        assert result.outcome == UpdateOutcome.RESTART
        assert require_pending_update().metadata["mode"] == "full"
    if flag_source == "reset":
        assert http.hosts == ["api.github.com", "github.com"]
    else:
        assert http.paths[1].endswith("/v2/CFA_setting.json")
    if flag_source == "legacy":
        assert http.paths[2].endswith("/v2/update_flag.txt")


@pytest.mark.parametrize(
    "kind,files",
    [
        ("full", {"changes.json": "{}", "MFW.exe": "bad"}),
        ("incremental", {"MFW.exe": "bad"}),
        ("incremental", {"changes.json": "invalid"}),
        ("incremental", {"changes.json": '{"added":["absent"]}'}),
        ("incremental", {"changes.json": '{"deleted":["../outside"]}'}),
        ("incremental", {"changes.json": '{"deleted":"bad"}'}),
        ("incremental", {"changes.json": '{"added":[1]}'}),
        ("incremental", {"changes.json": '{"deleted":["file"]}', "file": "bad"}),
    ],
)
def test_manifest_errors_keep_previous_pending_pair(operation, kind, files):
    request, http = operation
    request = replace(
        request, target=replace(request.target, kind=UpdateKind.APPLICATION)
    )
    before = pending_update()
    data = package(**files)
    http.replies.extend(
        [mirror(content=data, update_type=kind), data, response({}, 404)]
    )
    result = update(request)
    assert result.outcome == UpdateOutcome.FAILED
    assert result.failures[0].problem == Problem.BAD_ARCHIVE
    assert http.paths[-1].endswith("/releases/tags/v2")
    assert pending_update() == before


@pytest.mark.parametrize("extension", ["zip", "tgz"])
def test_incremental_manifest_in_wrapped_package(tmp_path, extension):
    path = tmp_path / "incoming"
    files = {"root/changes.json": b'{"modified":["MFW.exe"]}', "root/MFW.exe": b"app"}
    if extension == "zip":
        path.write_bytes(package(**files))
    else:
        path.write_bytes(tar_package(files))
    assert validate_staged_archive(path, incremental=True).path == path
    with pytest.raises(ValueError):
        validate_staged_archive(path, incremental=False)


@pytest.mark.parametrize("directory", ["./", "content/", "../other/", "/outside/"])
@pytest.mark.parametrize("extension", ["zip", "tgz"])
def test_directory_entries_are_checked_before_handoff(tmp_path, extension, directory):
    path = tmp_path / "incoming"
    if extension == "zip":
        path.write_bytes(package(**{directory: b"", "MFW.exe": b"app"}))
    else:
        with tarfile.open(path, "w:gz") as archive:
            entry = tarfile.TarInfo(directory)
            entry.type = tarfile.DIRTYPE
            archive.addfile(entry)
            archive.addfile(tarfile.TarInfo("MFW.exe"))
    if directory in ("./", "content/"):
        assert validate_staged_archive(path).path == path
    else:
        with pytest.raises(ValueError, match="Invalid archive member"):
            validate_staged_archive(path)


def seven_zip(**options):
    import py7zr

    stream = io.BytesIO()
    with py7zr.SevenZipFile(stream, "w", **options) as archive:
        archive.writestr(b"new contents", "MFW.exe")
    return stream.getvalue()


@pytest.mark.parametrize(
    "modified,accepted", [("missing.exe", False), ("MFW.exe", True)]
)
def test_incremental_seven_zip_requires_valid_manifest(operation, modified, accepted):
    import py7zr

    request, http = operation
    request = replace(request, target=replace(request.target, kind=UpdateKind.PROJECT))
    stream = io.BytesIO()
    with py7zr.SevenZipFile(stream, "w") as archive:
        archive.writestr(
            json.dumps({"modified": [modified]}).encode(), "wrapped/changes.json"
        )
        archive.writestr(b"new binary", "wrapped/MFW.exe")
    payload = stream.getvalue()
    http.replies.extend(
        [mirror(content=payload, update_type="incremental"), payload, response({}, 404)]
    )
    if accepted:
        assert update(request).outcome == UpdateOutcome.RESTART
        pending = require_pending_update()
        assert pending.package.name == "update.7z"
        assert pending.package.read_bytes() == payload
        assert pending.metadata["mode"] == "hotfix"
        assert http.calls[0][2]["current_version"] == ["v1"]
        return
    before = pending_update()
    assert update(request).outcome == UpdateOutcome.FAILED
    assert http.paths[-1].endswith("/releases/tags/v2")
    assert pending_update() == before


@pytest.mark.parametrize("sfx", [False, True])
def test_seven_zip_handoff_preserves_input_and_stages_only_the_archive(operation, sfx):
    request, http = operation
    source = Path("payload.exe" if sfx else "payload.7z")
    stub = b"MZstub7z\xbc\xaf'\x1c" + bytes(32) if sfx else b""
    archive = seven_zip()
    payload = stub + archive
    source.write_bytes(payload)
    result = update(
        replace(
            request,
            target=replace(request.target, source=UpdateSource.DROP),
            local_package=source,
        )
    )
    assert result.outcome == UpdateOutcome.RESTART
    pending = require_pending_update()
    assert pending.package.name == "update.7z"
    assert pending.package.read_bytes() == archive
    assert source.read_bytes() == payload
    assert not http.calls and not list(Path("update/staging").iterdir())


@pytest.mark.parametrize("fault", ["truncated", "encrypted", "corrupt", "gzip_footer"])
def test_damaged_payloads_fallback_before_handoff(operation, fault):
    request, http = operation
    request = replace(request, target=replace(request.target, kind=UpdateKind.PROJECT))
    if fault == "gzip_footer":
        payload = tar_package({"MFW.exe": b"hello"})[:-3]
    elif fault == "encrypted":
        payload = seven_zip(password="fixture")
    elif fault == "truncated":
        payload = seven_zip()[:-3]
    else:
        raw = bytearray(seven_zip())
        raw[33] ^= 0xFF
        payload = bytes(raw)
    before = pending_update()
    http.replies.extend([mirror(content=payload), payload, response({}, 404)])
    result = update(request)
    assert result.outcome == UpdateOutcome.FAILED
    assert result.failures[0].problem == Problem.BAD_ARCHIVE
    assert http.paths[-1] == "/repos/test/demo/releases/tags/v2"
    assert pending_update() == before


@pytest.mark.parametrize("local", [True, False])
def test_recovery_directory_is_exposed_if_both_renames_fail(
    operation, local, monkeypatch
):
    request, http = operation
    original = require_pending_update().package.read_bytes()
    data = package()
    if local:
        source = Path("local.zip")
        source.write_bytes(data)
        request = replace(
            request,
            target=replace(request.target, source=UpdateSource.DROP),
            local_package=source,
        )
    else:
        request = replace(
            request, target=replace(request.target, kind=UpdateKind.PROJECT)
        )
        http.replies.extend([mirror(content=data), data])
    rename = Path.rename

    def fail(path, dest):
        if path.name in ("ready", "previous"):
            raise PermissionError
        return rename(path, dest)

    with monkeypatch.context() as context:
        context.setattr(Path, "rename", fail)
        result = update(request)
    assert result.outcome == UpdateOutcome.FAILED
    assert result.recovery is not None
    assert (result.recovery / "update.zip").read_bytes() == original
    assert require_pending_update().package.read_bytes() == original
    assert "api.github.com" not in http.hosts
