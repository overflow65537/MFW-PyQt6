"""Local files and online downloads use exactly the external installer protocol."""

import json
import shutil
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile

import pytest
from update_http import OfflineHttp, github, mirror, require_pending_update

from app.desktop.contracts import UpdateKind, UpdateOutcome, UpdateSource, UpdateTarget
from app.desktop.update_worker import UpdateWorker
from app.update.models import UpdateQuery, UpdateRequest
from app.utils import local_update
from app.utils.local_update import (
    AttemptsExceeded,
    Staging,
    pending_update,
    stage_local_update_package,
)


def package(root, version):
    source = root / f"{version}.zip"
    with ZipFile(source, "w") as archive:
        archive.writestr("application", version)
    return source


def contents(directory):
    return {p.name: p.read_bytes() for p in directory.iterdir()}


@pytest.fixture
def existing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    first = stage_local_update_package(package(tmp_path, "v1"), version="v1")
    assert first is not None
    return first.parent, package(tmp_path, "v2")


@pytest.mark.parametrize(
    "failure", ["copy", "validate", "metadata", "inconsistent", "rename"]
)
def test_old_pair_survives_fault_at_each_handoff_step(existing, monkeypatch, failure):
    destination, replacement = existing
    before = contents(destination)
    fault = Mock(side_effect=OSError(failure))
    if failure == "copy":
        monkeypatch.setattr(shutil, "copy2", fault)
    elif failure == "validate":
        monkeypatch.setattr(local_update, "validate_staged_archive", fault)
    elif failure == "metadata":
        monkeypatch.setattr(local_update, "write_local_update_metadata", fault)
    elif failure == "inconsistent":
        monkeypatch.setattr(
            local_update, "write_local_update_metadata", lambda *a, **k: None
        )
    else:
        rename = Path.rename

        def fail(source, target):
            if source.name == "ready":
                fault()
            return rename(source, target)

        monkeypatch.setattr(Path, "rename", fail)
    with pytest.raises((OSError, ValueError)):
        stage_local_update_package(replacement, version="v2")
    assert contents(destination) == before
    assert require_pending_update().metadata["version"] == "v1"
    assert replacement.exists()
    assert not list((destination.parent / "staging").iterdir())


@pytest.mark.parametrize("extension", ["zip", "7z"])
def test_local_delta_cannot_replace_a_full_package(existing, extension):
    destination, replacement = existing
    before = contents(destination)
    source = replacement.with_suffix("." + extension)
    manifest = b'{"modified":["application"]}'
    if extension == "zip":
        with ZipFile(source, "w") as archive:
            archive.writestr("changes.json", manifest)
            archive.writestr("application", b"v2")
    else:
        import py7zr

        with py7zr.SevenZipFile(source, "w") as archive:
            archive.writestr(manifest, "changes.json")
            archive.writestr(b"v2", "application")
    raw = source.read_bytes()
    with pytest.raises(ValueError, match="manifest"):
        stage_local_update_package(source, version="v2")
    assert contents(destination) == before
    assert source.read_bytes() == raw
    assert not list((destination.parent / "staging").iterdir())


def test_missing_destination_recovers_after_interrupted_rename(existing, monkeypatch):
    destination, replacement = existing
    before = contents(destination)
    rename = Path.rename

    def fail(source, target):
        if source.name in {"previous", "ready"}:
            raise PermissionError("temporary lock")
        return rename(source, target)

    with monkeypatch.context() as context:
        context.setattr(Path, "rename", fail)
        with pytest.raises(OSError, match="previous"):
            stage_local_update_package(replacement, version="v2")
    assert not destination.exists()
    assert require_pending_update().metadata["version"] == "v1"
    assert contents(destination) == before
    assert require_pending_update().metadata["version"] == "v1"


@pytest.mark.parametrize("source", ["local", "github", "mirror"])
def test_external_reader_sees_a_matching_pair(existing, source, monkeypatch):
    destination, replacement = existing
    if source == "local":
        stage_local_update_package(replacement, version="v2")
    else:
        target = UpdateTarget(
            uuid4().hex,
            UpdateSource.MANUAL,
            UpdateKind.APPLICATION,
            "A",
            "",
            destination.parent.parent,
            "MFW",
            "v1",
        )
        http = OfflineHttp(monkeypatch)
        data = replacement.read_bytes()
        query = UpdateQuery("MFW-PyQt6", "test/demo", os="win", arch="x86_64")
        if source == "mirror":
            http.replies.append(mirror(content=data))
        else:
            http.replies.append(github("v2", "MFW-PyQt6-win-x86_64-v2.zip"))
        http.replies.append(data)
        request = UpdateRequest(
            target, query, cdk="dummy" if source == "mirror" else ""
        )
        worker = UpdateWorker(request)
        worker.run()
        assert worker.result is not None
        assert worker.result.outcome == UpdateOutcome.RESTART
        assert worker.files_released
    assert set(contents(destination)) == {"update_metadata.json", "update.zip"}
    metadata = json.loads(
        (destination / "update_metadata.json").read_text(encoding="utf-8")
    )
    assert metadata["source"] == source
    assert metadata["mode"] == "full"
    assert metadata["attempts"] == 0
    assert metadata["version"] == "v2"
    with ZipFile(destination / metadata["package_name"]) as archive:
        assert archive.read("application") == b"v2"
    assert require_pending_update().package == destination / "update.zip"
    assert not list((destination.parent / "staging").iterdir())


def test_invalid_zip_is_rejected_even_with_the_right_suffix(existing):
    destination, replacement = existing
    before = contents(destination)
    replacement.write_bytes(b"not an archive")
    with pytest.raises(ValueError):
        stage_local_update_package(replacement)
    assert contents(destination) == before


def test_cancel_at_publication_boundary_leaves_existing_installation_alone(existing):
    destination, replacement = existing
    before = contents(destination)
    assert stage_local_update_package(replacement, cancelled=lambda: True) is None
    assert contents(destination) == before


def test_retry_limit_retires_only_the_exact_pair(existing):
    destination, replacement = existing
    path = destination / "update_metadata.json"
    path.write_text(json.dumps({"package_name": str(replacement), "attempts": 2}))
    assert pending_update() is None
    assert replacement.exists()
    path.write_text(json.dumps({"package_name": "update.zip", "attempts": 2}))
    with pytest.raises(AttemptsExceeded):
        pending_update()
    assert not contents(destination)
    assert replacement.exists()


def test_cannot_reuse_or_escape_another_operation(existing):
    with pytest.raises(ValueError):
        Staging("../new_version")
    operation_id = uuid4().hex
    with Staging(operation_id) as original:
        with pytest.raises(FileExistsError), Staging(operation_id):
            pytest.fail("same ID entered twice")
        assert original.directory.exists()


@pytest.mark.parametrize("extension", [".tar.gz", ".7z", ".exe"])
def test_local_format_is_detected_before_publication(existing, extension):
    import tarfile

    destination, replacement = existing
    source = replacement.with_suffix(extension)
    if extension == ".tar.gz":
        with tarfile.open(source, "w:gz") as archive:
            archive.add(replacement, arcname="application")
    elif extension == ".7z":
        py7zr = pytest.importorskip("py7zr")
        with py7zr.SevenZipFile(source, "w") as archive:
            archive.write(replacement, "application")
    else:
        source.write_bytes(b"zip stub" + replacement.read_bytes())
    staged = stage_local_update_package(source)
    assert staged is not None
    assert staged == destination / (
        "update" + (".zip" if extension == ".exe" else extension)
    )
    assert staged.read_bytes() == source.read_bytes()
    assert require_pending_update().package == staged
