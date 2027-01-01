"""One local, read-only Interface document for a specific bundle."""

import logging
from copy import deepcopy
from pathlib import Path
from typing import Any

import jsonc

from app.core.service.i18n_service import I18nService
from hotfix_extract import (
    CFA_SETTING_FILENAME,
    LEGACY_UPDATE_FLAG_FILENAME,
    apply_cfa_embedded_to_interface,
    read_cfa_setting,
)

logger = logging.getLogger(__name__)


def interface_path(bundle: Path) -> Path:
    if bundle.is_file() and bundle.name in ("interface.jsonc", "interface.json"):
        return bundle
    for name in ("interface.jsonc", "interface.json"):
        path = bundle / name
        if path.is_file():
            return path
    raise FileNotFoundError(f"Missing interface.jsonc or interface.json in {bundle}")


class InterfaceDocument:
    _file_text_fields = {"contact", "license", "welcome", "description"}

    def __init__(self, path: Path | str, language: str = "zh_cn", *, strict_imports: bool = False):
        self._interface_path: Path | None = interface_path(Path(path).resolve())
        self._interface_dir = self._interface_path.parent
        self._current_language = language
        self._i18n_service = I18nService(language=language)
        with self._interface_path.open(encoding="utf-8") as file:
            self._original_interface = jsonc.load(file)
        if (
            not isinstance(self._original_interface, dict)
            or not self._original_interface
        ):
            raise ValueError("Invalid Interface")
        apply_cfa_embedded_to_interface(
            self._original_interface, self._resolve_cfa_bundle_path()
        )
        self._resolve_imports(strict_imports)
        self._load_translations()
        self._translate_interface()

    def get_interface(self) -> dict[str, Any]:
        return self._translated_interface

    def get_original_interface(self) -> dict[str, Any]:
        return self._original_interface

    @property
    def i18n_service(self) -> I18nService:
        return self._i18n_service

    def _load_translations(self):
        """加载翻译文件到 i18n 服务"""
        if not self._original_interface:
            return
        # 委托给 I18nService，根据当前语言从 interface 中加载翻译
        self._i18n_service.load_translations_from_interface(
            self._original_interface, self._interface_dir
        )

    def _translate_interface(self):
        """翻译整个 interface 配置。"""
        if not self._original_interface:
            logger.warning("原始 interface 配置为空，无法翻译")
            self._translated_interface = {}
            return

        translated = deepcopy(self._original_interface)

        # 翻译顶层字段
        self._translate_dict(translated)

        # 尝试将可能指向文本文件的字段展开
        self._resolve_text_fields_from_files(translated)

        logger.debug(f"interface 配置翻译完成，当前语言: {self._current_language}")

        # 自动补全label字段：如果label不存在或为空，用name填充
        self._auto_fill_label(translated)
        self._translated_interface = translated

    def _translate_dict(self, data: Any) -> Any:
        """
        递归翻译字典中的所有值

        Args:
            data: 要翻译的数据（可以是 dict, list, str 等）

        Returns:
            翻译后的数据
        """
        if isinstance(data, dict):
            # 递归翻译字典中的每个固定值
            for key, value in data.items():
                if key == "pipeline_override":
                    continue
                # 特殊处理 label, icon, description, title, welcome, contact, "doc", "pattern_msg"等需要翻译的字段
                if key in (
                    "label",
                    "icon",
                    "description",
                    "license",
                    "title",
                    "welcome",
                    "contact",
                    "doc",
                    "pattern_msg",
                ) and isinstance(value, str):
                    data[key] = self._i18n_service.translate_text(value)
                elif isinstance(value, (dict, list)):
                    data[key] = self._translate_dict(value)

        elif isinstance(data, list):
            # 递归翻译列表中的每个元素
            for i, item in enumerate(data):
                if isinstance(item, (dict, list)):
                    data[i] = self._translate_dict(item)

        # 其他类型不处理，保持原样返回,防止破坏结构
        return data

    def _resolve_text_fields_from_files(self, data: Any):
        """
        递归检查指定字段，如果对应值指向存在的文本文件则读取其内容
        """
        if isinstance(data, dict):
            for key, value in data.items():
                if key == "pipeline_override":
                    continue
                if key in self._file_text_fields and isinstance(value, str):
                    data[key] = self._try_load_text_from_path(value)
                else:
                    self._resolve_text_fields_from_files(value)

        elif isinstance(data, list):
            for item in data:
                self._resolve_text_fields_from_files(item)

    @staticmethod
    def _looks_like_local_text_file_path(candidate: str) -> bool:
        """内联说明/HTML 不能当文件名；macOS 单段超过 NAME_MAX(255) 时 stat 会 ENAMETOOLONG。"""
        if any(ch in candidate for ch in ("\n", "\r", "\x00")):
            return False
        lowered = candidate.lower()
        if lowered.startswith(("http://", "https://", "file:")):
            return False
        parts = Path(candidate).parts or (candidate,)
        try:
            return all(len(part.encode("utf-8")) <= 255 for part in parts)
        except UnicodeEncodeError:
            return False

    def _try_load_text_from_path(self, value: str) -> str:
        """
        尝试将字符串当作文件路径读取文本内容，读取失败则返回原始字符串
        """
        if not value:
            return value

        candidate = value.strip()
        if not candidate or not self._looks_like_local_text_file_path(candidate):
            return value

        target_path = Path(candidate)
        if not target_path.is_absolute():
            target_path = self._interface_dir / target_path

        try:
            if not target_path.exists() or not target_path.is_file():
                return value
        except OSError:
            return value

        try:
            with open(target_path, "r", encoding="utf-8") as f:
                return f.read()
        except (OSError, UnicodeDecodeError):
            return value

    def _resolve_cfa_bundle_path(self) -> Path:
        """解析 CFA_setting.json 所在资源包根目录（interface 目录或其上级）。"""
        interface_dir = self._interface_dir.resolve()
        current = interface_dir
        for _ in range(8):
            if read_cfa_setting(current) is not None:
                return current
            if (current / CFA_SETTING_FILENAME).is_file() or (
                current / LEGACY_UPDATE_FLAG_FILENAME
            ).is_file():
                return current
            parent = current.parent
            if parent == current:
                break
            current = parent
        return interface_dir

    def _normalize_setting_entries(self, value: Any) -> list[dict[str, Any]]:
        """Normalize PI setting field to a list of section dictionaries."""
        if isinstance(value, dict):
            return [deepcopy(value)]
        if isinstance(value, list):
            return [deepcopy(item) for item in value if isinstance(item, dict)]
        return []

    @staticmethod
    def _normalize_pretask(value: Any) -> list[dict[str, Any]]:
        """Normalize pretask field from object|object[] to a list of pretask dicts.

        Per PI v2.7.0, pretask can be a single object or an array of objects.
        """
        if isinstance(value, dict):
            return [deepcopy(value)]
        if isinstance(value, list):
            return [deepcopy(item) for item in value if isinstance(item, dict)]
        return []

    def _apply_normalized_pretask(self, pretasks: list[dict[str, Any]]) -> None:
        """Store normalized pretask list back to original_interface."""
        if pretasks:
            self._original_interface["pretask"] = pretasks
        else:
            self._original_interface.pop("pretask", None)

    def _merge_global_option_names(self, target: list[str], value: Any) -> None:
        """Append global_option names preserving first occurrence."""
        if not isinstance(value, list):
            return
        seen = set(target)
        for item in value:
            if not isinstance(item, str):
                continue
            name = item.strip()
            if not name or name in seen:
                continue
            target.append(name)
            seen.add(name)

    def _normalize_setting_from_global_option(self, global_options: list[str]) -> None:
        """Convert merged legacy global_option into the first setting section."""
        native_sections = self._normalize_setting_entries(
            self._original_interface.get("setting")
        )
        sections: list[dict[str, Any]] = []
        if global_options:
            sections.append(
                {
                    "name": "global_option",
                    "label": "Global Option",
                    "option": list(global_options),
                    "default_expand": True,
                }
            )
        sections.extend(native_sections)
        self._original_interface["setting"] = sections
        self._original_interface.pop("global_option", None)

    @staticmethod
    def _check_fragment(data: dict) -> None:
        """Sharing must have complete declarations, including imported input fields."""
        options = data.get("option", {})
        if not isinstance(options, dict) or not all(isinstance(v, dict) for v in options.values()):
            raise ValueError("Invalid Interface option declarations")
        for definition in options.values():
            for key in ("inputs", "hotkeys", "cases"):
                fields = definition.get(key, [])
                if not isinstance(fields, list) or not all(
                    isinstance(field, dict)
                    and isinstance(field.get("name"), str)
                    and field["name"].strip()
                    for field in fields
                ):
                    raise ValueError(f"Invalid Interface {key} declarations")
        for key in ("task", "preset", "group", "setting", "pretask"):
            items = data.get(key, [])
            if key == "pretask" and isinstance(items, dict):
                continue
            if not isinstance(items, list) or not all(isinstance(v, dict) for v in items):
                raise ValueError(f"Invalid Interface {key} declarations")
        names = data.get("global_option", [])
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise ValueError("Invalid Interface global_option")

    def _resolve_imports(self, strict: bool = False) -> None:
        """
        解析 interface 的 import 字段并合并 PI 片段。
        v2.8: global_option 合并后转入 setting，runtime 不再单独消费 global_option。
        v2.7: pretask 合并为有序列表：主文件先，再按 import 顺序依次追加。
        """
        import_paths = self._original_interface.get("import", [])
        if strict:
            self._check_fragment(self._original_interface)
            if not isinstance(import_paths, list):
                raise ValueError("Invalid Interface import list")
        merged_global_options: list[str] = []
        self._merge_global_option_names(
            merged_global_options, self._original_interface.get("global_option")
        )
        merged_pretasks: list[dict[str, Any]] = self._normalize_pretask(
            self._original_interface.get("pretask")
        )

        for rel_path in import_paths if isinstance(import_paths, list) else ():
            try:
                if not isinstance(rel_path, str) or not rel_path.strip():
                    raise ValueError("Invalid Interface import path")
                target = self._interface_dir / rel_path.strip()
                with target.open(encoding="utf-8") as file:
                    imported = jsonc.load(file)
                if not isinstance(imported, dict):
                    raise TypeError("Invalid Interface fragment")
                if strict:
                    self._check_fragment(imported)
            except (OSError, TypeError, ValueError, jsonc.JSONDecodeError) as exc:
                if strict:
                    raise
                logger.warning("跳过无效的 Interface 导入 %s (%s)", rel_path, type(exc).__name__)
                continue

            if isinstance(imported.get("task"), list):
                base_tasks = self._original_interface.setdefault("task", [])
                if not isinstance(base_tasks, list):
                    base_tasks = []
                    self._original_interface["task"] = base_tasks
                base_tasks.extend(imported["task"])
            if isinstance(imported.get("option"), dict):
                base_option = self._original_interface.setdefault("option", {})
                if not isinstance(base_option, dict):
                    base_option = {}
                    self._original_interface["option"] = base_option
                base_option.update(imported["option"])
            if isinstance(imported.get("preset"), list):
                base_preset = self._original_interface.setdefault("preset", [])
                if not isinstance(base_preset, list):
                    base_preset = []
                    self._original_interface["preset"] = base_preset
                base_preset.extend(imported["preset"])
            if isinstance(imported.get("global_option"), list):
                self._merge_global_option_names(
                    merged_global_options, imported.get("global_option")
                )
            if imported.get("pretask") is not None:
                merged_pretasks.extend(self._normalize_pretask(imported["pretask"]))
            groups = imported.get("group")
            if isinstance(groups, list):
                base_group = self._original_interface.setdefault("group", [])
                if not isinstance(base_group, list):
                    base_group = []
                    self._original_interface["group"] = base_group
                existing_names = {
                    g.get("name") for g in base_group if isinstance(g, dict)
                }
                for grp in groups:
                    if isinstance(grp, dict) and grp.get("name") not in existing_names:
                        base_group.append(deepcopy(grp))
                        existing_names.add(grp["name"])
            imported_setting = self._normalize_setting_entries(imported.get("setting"))
            if imported_setting:
                base_setting = self._original_interface.setdefault("setting", [])
                if not isinstance(base_setting, list):
                    base_setting = []
                    self._original_interface["setting"] = base_setting
                base_setting.extend(imported_setting)

        self._normalize_setting_from_global_option(merged_global_options)
        self._apply_normalized_pretask(merged_pretasks)
        # 合并完成后移除 import 字段，避免下游误用
        self._original_interface.pop("import", None)

    def _auto_fill_label(self, data: Any):
        """
        递归自动补全label字段：如果label不存在或为空，用name字段的值填充

        Args:
            data: 要处理的数据
        """
        if isinstance(data, dict):
            # 如果有name字段但没有label字段，用name填充
            if isinstance(data.get("name"), str) and not data.get("label"):
                data["label"] = data["name"]

            # 递归处理字典中的每个值
            for key, value in data.items():
                if key != "pipeline_override":
                    self._auto_fill_label(value)

        elif isinstance(data, list):
            # 递归处理列表中的每个元素
            for i, item in enumerate(data):
                self._auto_fill_label(item)
