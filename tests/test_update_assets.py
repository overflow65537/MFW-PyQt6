"""Package selection against the six official build targets and resource bundles."""

from itertools import product

import pytest
from update_http import github

from app.update.assets import select_asset
from app.update.models import (
    UpdateKind,
    UpdateQuery,
    UpdateRequest,
    UpdateSource,
    UpdateTarget,
)

PLATFORMS = list(product(("win", "linux", "macos"), ("x86_64", "aarch64")))


def choose(tmp_path, names, *, os="win", arch="x86_64", kind=UpdateKind.APPLICATION):
    target = UpdateTarget(
        "op", UpdateSource.MANUAL, kind, "cfg", "demo", tmp_path, "demo", "v1"
    )
    request = UpdateRequest(target, UpdateQuery(os=os, arch=arch, multiplatform=True))
    result = select_asset(github("v2", *names)["assets"], request, "v2")
    return result["name"] if result else None


@pytest.mark.parametrize("system,arch", PLATFORMS)
def test_build_matrix(tmp_path, system, arch):
    names = [
        f"MFW-PyQt6-{os}-{cpu}-v2.{('zip' if os == 'win' else 'tar.gz')}"
        for os, cpu in PLATFORMS
    ]
    expected = next(name for name in names if f"-{system}-{arch}-" in name)
    assert choose(tmp_path, names, os=system, arch=arch) == expected
    names.remove(expected)
    names.extend(
        [
            "demo.zip",
            "MFW-PyQt6.zip",
            f"MFW-PyQt6-{system}-v2.zip",
            f"MFW-PyQt6-{system}-{arch}-symbols.zip",
        ]
    )
    assert choose(tmp_path, names, os=system, arch=arch) is None


@pytest.mark.parametrize(
    "names,expected",
    [
        (["demo-win-x64.7z", "demo-windows-amd64.zip"], "demo-windows-amd64.zip"),
        (["demo.exe", "demo.7z", "demo.tar.gz"], "demo.tar.gz"),
        (["demo.7z", "demo.msi", "demo.rar"], None),
        (["demo-linux-x64.zip", "demo-win-arm64.zip", "demo-win32.zip"], None),
        (["demo-darwin-amd64.zip", "demo-arm64.zip", "demo-win-x86.zip"], None),
        (["demo.7z", "demo.tgz", "demo-win-x86_64.zip"], "demo-win-x86_64.zip"),
    ],
)
def test_bundle_accepts_only_installable_packages(tmp_path, names, expected):
    assert choose(tmp_path, names, kind=UpdateKind.BUNDLE) == expected


def test_project_external_updater_accepts_7zip_and_prefers_native_archives(tmp_path):
    assert (
        choose(tmp_path, ["demo-win-x64.7z", "setup.msi"], kind=UpdateKind.PROJECT)
        == "demo-win-x64.7z"
    )
    assert (
        choose(
            tmp_path,
            ["demo-linux.zip", "demo-linux.tar.gz"],
            os="linux",
            kind=UpdateKind.PROJECT,
        )
        == "demo-linux.tar.gz"
    )
