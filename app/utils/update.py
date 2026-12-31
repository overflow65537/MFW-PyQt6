#   This file is part of MFW-ChainFlow Assistant.

#   MFW-ChainFlow Assistant is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License,
#   or (at your option) any later version.

#   MFW-ChainFlow Assistant is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See
#   the GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with MFW-ChainFlow Assistant. If not, see <https://www.gnu.org/licenses/agpl-3.0.html>.

#   Contact: err.overflow@gmail.com
#   Copyright (C) 2024-2025  MFW-ChainFlow Assistant. All rights reserved.

"""
MFW-ChainFlow Assistant
MFW-ChainFlow Assistant 更新单元
作者:overflow65537
"""

import shutil
import tarfile
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from threading import Event
from typing import Any, Literal

from PySide6.QtCore import QThread, Signal

from app.core.config.locks import bundle_lock
from app.desktop.update_messages import describe
from app.desktop.update_request import prepare_request
from app.update import engine
from app.update.models import Stage, UpdateOutcome, UpdateResult, UpdateSource
from app.update.transport import Cancelled
from app.utils.archive_seven import (
    extract_7z_filtered_tree,
    import_py7zr,
    path_readable_by_py7zr,
)
from app.utils.local_update import path_is_zip_backed_archive
from app.utils.logger import logger
from hotfix_extract import (
    extract_agent_folder_from_archive,
    sync_interface_after_hotfix,
)


def collect_hotfix_resource_dirs(
    interface_data: dict,
    bundle_base: Path,
) -> list[Path]:
    """收集热更新前需备份并清理 pipeline 的资源目录。

    来源：interface.resource[].path 与 controller[].attach_resource_path。
    路径解析与 task_flow.load_resources 一致（相对 bundle 根目录）。
    """
    seen: set[str] = set()
    dirs: list[Path] = []
    base = bundle_base.resolve()

    def _try_add(raw_path: object) -> None:
        if not isinstance(raw_path, str):
            return
        stripped = raw_path.strip()
        if not stripped or stripped in seen:
            return
        seen.add(stripped)
        normalized = stripped.replace("{PROJECT_DIR}", "").strip().lstrip("\\/")
        if not normalized:
            return
        resolved = (base / normalized).resolve()
        if resolved.is_dir():
            dirs.append(resolved)

    for resource in interface_data.get("resource", []):
        if not isinstance(resource, dict):
            continue
        paths = resource.get("path", [])
        if isinstance(paths, str):
            _try_add(paths)
        elif isinstance(paths, list):
            for item in paths:
                _try_add(item)

    for controller in interface_data.get("controller", []):
        if not isinstance(controller, dict):
            continue
        attach_paths = controller.get("attach_resource_path", [])
        if isinstance(attach_paths, str):
            _try_add(attach_paths)
        elif isinstance(attach_paths, list):
            for item in attach_paths:
                _try_add(item)

    return dirs


class Update(QThread):
    progress = Signal(object, object)
    notice = Signal(str, str)
    reported = Signal(object)
    released = Signal()

    def __init__(self, target, interface, *, quiet=False, request=None):
        super().__init__()
        self.target = target
        self.interface = interface
        self.request = request or prepare_request(target, interface)
        self.quiet = quiet
        self.result = self.recovery = None
        self.files_released = False
        self._stopped = Event()
        self.latest_update_version = target.version

    def stop(self):
        self._stopped.set()

    def run(self):
        try:
            if self.target.source == UpdateSource.CHECK:
                result = engine.check(self.request, cancelled=self._stopped.is_set)
            else:
                result = engine.update(
                    self.request,
                    cancelled=self._stopped.is_set,
                    progress=self._progress,
                    hotfix=self._apply_hotfix,
                )
            self.result = describe(result)
        except Exception as exc:  # noqa: BLE001 - settle the worker without logging URLs
            logger.error("更新异常 %s %s", self.target.operation_id, type(exc).__name__)
            self.result = UpdateResult(
                self.target, UpdateOutcome.FAILED, self.tr("Failed to update")
            )
        finally:
            if self.result:
                if not self.quiet and self.target.source != UpdateSource.CHECK:
                    if self.result.outcome == UpdateOutcome.FAILED:
                        self.notice.emit("error", self.result.message)
                    elif self.result.outcome == UpdateOutcome.CURRENT:
                        self.notice.emit("info", self.tr("Already up to date."))
                    elif self.result.outcome == UpdateOutcome.RESTART:
                        self.notice.emit("success", self.tr("Download complete"))
                self.reported.emit(self.result)
            self.files_released = True
            self.released.emit()

    def _progress(self, event):
        if event.stage in (Stage.DOWNLOAD, Stage.RELEASE):
            self.progress.emit(event.received, event.total)

    def _apply_hotfix(self, staging, archive, extension, release):
        self.latest_update_version = release.version
        work = staging.directory
        archive = archive.rename(work / ("hotfix" + extension))
        try:
            with bundle_lock(self.target.directory, update=True):
                root = self.extract_zip(
                    archive, work / "staged", classic_archives_only=True
                )
                if (
                    not root
                    or not root.resolve().is_relative_to(work.resolve())
                    or not any(
                        (root / name).is_file()
                        for name in ("interface.json", "interface.jsonc")
                    )
                ):
                    raise ValueError("Missing hotfix interface")
                if not extract_agent_folder_from_archive(archive, root):
                    raise RuntimeError("Failed to extract agent folder")
                if self._stopped.is_set():
                    raise Cancelled
                self._install_hotfix(self.target.directory, root, work / "backup")
        finally:
            staging.recovery = self.recovery

    def _install_hotfix(self, bundle: Path, staged: Path, backup: Path) -> None:
        """备份会整体替换的目录及其余覆盖文件，保留未参与更新的本地文件。"""
        replacements = [
            path / "pipeline"
            for path in collect_hotfix_resource_dirs(self.interface, bundle)
        ]
        if (staged / "agent").is_dir():
            replacements.append(bundle / "agent")
        interfaces = [bundle / "interface.jsonc", bundle / "interface.json"]
        targets = set(interfaces)
        targets.update(
            bundle / path.relative_to(staged)
            for path in staged.rglob("*")
            if path.is_file()
        )
        # 目录替换包含其下的全部文件，只备份、恢复一次。
        directories = [
            d
            for d in dict.fromkeys(replacements)
            if not any(parent in replacements for parent in d.parents)
        ]
        files = [
            p for p in targets if not any(p.is_relative_to(d) for d in directories)
        ]
        originals = {}
        reserved = (Path.cwd() / "update").resolve()
        for path in [*directories, *files]:
            if path.resolve().is_relative_to(reserved) or reserved.is_relative_to(
                path.resolve()
            ):
                raise ValueError(f"Reserved hotfix target: {path}")
            if not path.resolve().is_relative_to(bundle):
                raise ValueError(f"Invalid hotfix target: {path}")
            if not path.exists():
                continue
            saved = backup / path.relative_to(bundle)
            saved.parent.mkdir(parents=True, exist_ok=True)
            if path.is_dir():
                shutil.copytree(path, saved)
            else:
                shutil.copy2(path, saved)
            originals[path] = saved

        try:
            for directory in directories:
                if directory.is_dir():
                    shutil.rmtree(directory)
            shutil.copytree(staged, bundle, dirs_exist_ok=True)
            if not sync_interface_after_hotfix(
                interfaces, str(self.latest_update_version or ""), bundle
            ):
                raise RuntimeError("failed to sync hotfix interface")
        except Exception:
            restore_failed = False
            for path in [*directories, *files]:
                try:
                    saved = originals.get(path)
                    if saved is not None and saved.is_file():
                        shutil.copy2(saved, path)
                        continue
                    if path.is_dir():
                        shutil.rmtree(path)
                    else:
                        path.unlink(missing_ok=True)
                    if saved is not None:
                        shutil.copytree(saved, path)
                except OSError:
                    restore_failed = True
                    logger.exception("恢复热更新文件失败: %s", path)
            if restore_failed and backup.exists():
                # Mark the whole staging directory for recovery.
                self.recovery = backup
                logger.error("热更新回滚未完成，原始文件已保留在 %s", backup)
            raise

    def extract_archive(
        self,
        archive_path,
        extract_to,
        flatten_assets=False,
        *,
        classic_archives_only: bool = False,
    ) -> Path | None:
        target_path = Path(archive_path)
        normalized_name = target_path.name.lower()

        if classic_archives_only and not (
            normalized_name.endswith(".zip")
            or normalized_name.endswith(".tar.gz")
            or normalized_name.endswith(".tgz")
        ):
            logger.warning(
                "热更新路径仅支持 zip 与 tar.gz/tgz: %s",
                target_path.name,
            )
            return None

        if normalized_name.endswith(".tar.gz") or normalized_name.endswith(".tgz"):
            archive_type = "tar"
        elif normalized_name.endswith(".zip"):
            archive_type = "zip"
        elif normalized_name.endswith(".7z"):
            if not path_readable_by_py7zr(target_path):
                logger.warning("7z 无法打开: %s", target_path.name)
                return None
            archive_type = "seven_zip"
        elif normalized_name.endswith(".exe"):
            if path_is_zip_backed_archive(target_path):
                archive_type = "zip"
            elif path_readable_by_py7zr(target_path):
                archive_type = "seven_zip"
            else:
                logger.warning(
                    "exe 既不是 ZIP 容器也不是 7z SFX，无法解压: %s",
                    target_path.name,
                )
                return None
        else:
            logger.warning(
                "未知压缩格式: %s，默认按照 zip 处理",
                target_path.name,
            )
            archive_type = "zip"

        return self._perform_archive_extraction(
            target_path, extract_to, flatten_assets, archive_type
        )

    def extract_zip(
        self,
        zip_file_path,
        extract_to,
        flatten_assets=False,
        *,
        classic_archives_only: bool = False,
    ):
        return self.extract_archive(
            zip_file_path,
            extract_to,
            flatten_assets,
            classic_archives_only=classic_archives_only,
        )

    def _perform_archive_extraction(
        self,
        archive_path: Path,
        extract_to: Path | str,
        flatten_assets: bool,
        archive_type: Literal["zip", "tar", "seven_zip"],
    ) -> Path | None:
        extract_to_path = Path(extract_to)
        extract_to_path.mkdir(parents=True, exist_ok=True)

        def _normalize_parts(parts: tuple[str, ...]) -> tuple[str, ...]:
            return tuple(part for part in parts if part and part != ".")

        interface_names = {"interface.json", "interface.jsonc"}
        final_root: Path | None = None

        try:
            if archive_type == "zip":
                with zipfile.ZipFile(
                    archive_path, "r", metadata_encoding="utf-8"
                ) as archive:
                    members = archive.namelist()
                    interface_dir_parts = self._determine_interface_dir(
                        members, _normalize_parts, interface_names
                    )
                    self._extract_members_filtered(
                        archive,
                        members,
                        interface_dir_parts,
                        extract_to_path,
                        _normalize_parts,
                    )
                    final_root = self._resolve_final_root(
                        extract_to_path, interface_dir_parts
                    )
            elif archive_type == "tar":
                with tarfile.open(archive_path, "r:*") as archive:
                    members = archive.getmembers()
                    member_names = [member.name for member in members]
                    interface_dir_parts = self._determine_interface_dir(
                        member_names, _normalize_parts, interface_names
                    )
                    self._extract_members_filtered(
                        archive,
                        members,
                        interface_dir_parts,
                        extract_to_path,
                        _normalize_parts,
                    )
                    final_root = self._resolve_final_root(
                        extract_to_path, interface_dir_parts
                    )
            elif archive_type == "seven_zip":
                if import_py7zr() is None:
                    logger.error("未安装 py7zr，无法解压 7z / 7z SFX 更新包")
                    return None
                final_root = extract_7z_filtered_tree(
                    archive_path,
                    extract_to_path,
                    interface_names=interface_names,
                    normalize_parts=_normalize_parts,
                )
                if not final_root:
                    return None
            else:
                logger.error("不支持的 archive_type: %s", archive_type)
                return None

            if flatten_assets and final_root:
                self._normalize_assets_package(final_root)
            return final_root or extract_to_path
        except Exception as e:
            logger.exception("解压文件时出错 %s", e)
            return None

    def _determine_interface_dir(
        self,
        members: list[str],
        normalize: Callable[[tuple[str, ...]], tuple[str, ...]],
        interface_names: set[str],
    ) -> tuple[str, ...] | None:
        for member in members:
            member_path = PurePosixPath(member)
            if member_path.is_absolute() or ".." in member_path.parts or "\\" in member:
                raise ValueError("Invalid archive path")
            if member_path.name.lower() in interface_names:
                return normalize(member_path.parent.parts)
        return None

    def _extract_members_filtered(
        self,
        archive: Any,
        members: list[Any],
        interface_dir_parts: tuple[str, ...] | None,
        extract_to_path: Path,
        normalize: Callable[[tuple[str, ...]], tuple[str, ...]],
    ) -> None:
        for member in members:
            member_name = member if isinstance(member, str) else member.name
            member_path = PurePosixPath(member_name)
            member_parts = normalize(member_path.parts)
            if (
                interface_dir_parts
                and member_parts[: len(interface_dir_parts)] != interface_dir_parts
            ):
                continue
            if isinstance(archive, tarfile.TarFile):
                if not (member.isfile() or member.isdir()):
                    raise ValueError("Unsupported archive entry")
                archive.extract(member, extract_to_path, filter="data")
            else:
                archive.extract(member, extract_to_path)

    def _resolve_final_root(
        self, extract_to_path: Path, interface_dir_parts: tuple[str, ...] | None
    ) -> Path:
        if interface_dir_parts:
            return extract_to_path.joinpath(*interface_dir_parts)
        return extract_to_path

    def _normalize_assets_package(self, extract_to):
        """
        针对只包含一个文件夹的资源包，将 assets 和 interface.json 平移到目标目录。
        检测到 change[s]?.json 后会直接返回，因为这类包已经在目标目录中。
        """
        target_path = Path(extract_to)
        if not target_path.exists():
            return

        change_markers = [
            target_path / name for name in ("change.json", "changes.json")
        ]
        if any(marker.exists() for marker in change_markers):
            return

        candidates = [
            entry
            for entry in target_path.iterdir()
            if entry.is_dir() and entry.name not in {"__MACOSX", ".DS_Store"}
        ]
        if len(candidates) != 1:
            return

        candidate_dir = candidates[0]
        interface_file = candidate_dir / "interface.json"
        if not interface_file.exists():
            return

        assets_src = candidate_dir / "assets"
        assets_dest = target_path / "assets"
        if assets_src.exists():
            if assets_dest.exists():
                shutil.rmtree(assets_dest)
            shutil.move(str(assets_src), str(assets_dest))

        interface_dest = target_path / "interface.json"
        if interface_dest.exists():
            interface_dest.unlink()
        shutil.move(str(interface_file), str(interface_dest))

        try:
            remaining = list(candidate_dir.iterdir())
            if not remaining:
                candidate_dir.rmdir()
        except Exception as cleanup_error:
            logger.debug(f"清理临时目录失败 {candidate_dir}: {cleanup_error}")


class MultiResourceUpdate(Update):
    """Compatibility until the desktop queue accepts UpdateRequest directly."""
