"""Release assembly must leave the other files in the distribution root intact."""

import io
import os
import tarfile
import zipfile

import pytest

from tools.packaging import fetch_mfw_updater as fetch
from tools.packaging.codesign_macos_release import collect_release_macho_files


@pytest.mark.parametrize("platform", ["win", "linux", "macos"])
@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_release_contains_one_root_updater(tmp_path, monkeypatch, platform, arch):
    binary = "MFWUpdater.exe" if platform == "win" else "MFWUpdater"
    suffix = "zip" if platform == "win" else "tar.gz"
    asset = f"MFWUpdater-{platform}-{arch}.{suffix}"
    release = {"assets": [{"name": asset, "browser_download_url": "fixture"}]}
    monkeypatch.setattr(fetch, "resolve_release", lambda *args: release)
    payload = b"\xcf\xfa\xed\xfe" if platform == "macos" else b"new"

    def download(url, target, token):
        assert url == "fixture" and target.name == asset
        if platform == "win":
            with zipfile.ZipFile(target, "w") as output:
                output.writestr(binary, payload)
        else:
            with tarfile.open(target, "w:gz") as output:
                info = tarfile.TarInfo(binary)
                info.size = len(payload)
                output.addfile(info, io.BytesIO(payload))

    monkeypatch.setattr(fetch, "_download_file", download)
    main = tmp_path / "app"
    main.write_bytes(b"unrelated")
    (tmp_path / binary).write_bytes(b"old")
    updater = fetch.fetch_mfw_updater(
        repo="fixture", platform=platform, arch=arch, output_dir=tmp_path
    )
    assert updater == tmp_path / binary
    assert updater.read_bytes() == payload and main.read_bytes() == b"unrelated"
    assert set(tmp_path.iterdir()) == {main, updater}
    if platform != "win" and os.name != "nt":
        assert updater.stat().st_mode & 0o111
    if platform == "macos":
        assert collect_release_macho_files(tmp_path) == [updater]


@pytest.mark.parametrize(
    "extra", ["../escape", "python.dll", "MFWUpdater/MFWUpdater.exe"]
)
def test_refuse_extra_updater_files(tmp_path, extra):
    path = tmp_path / "asset.zip"
    with zipfile.ZipFile(path, "w") as output:
        output.writestr("MFWUpdater.exe", b"new")
        output.writestr(extra, b"dependency")
    with pytest.raises(RuntimeError, match="single regular file"):
        fetch.extract_archive(path, tmp_path / "MFWUpdater.exe")
    assert list(tmp_path.iterdir()) == [path]


def test_refuse_tar_link(tmp_path):
    path = tmp_path / "asset.tar.gz"
    with tarfile.open(path, "w:gz") as output:
        info = tarfile.TarInfo("MFWUpdater")
        info.type = tarfile.SYMTYPE
        info.linkname = "../outside"
        output.addfile(info)
    with pytest.raises(RuntimeError, match="single regular file"):
        fetch.extract_archive(path, tmp_path / "MFWUpdater")
    assert list(tmp_path.iterdir()) == [path]
