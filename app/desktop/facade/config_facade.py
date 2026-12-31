from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.core.config.repository import ConfigLoadError
from app.core.item import ConfigItem
from app.desktop.config_service import ConfigService
from app.desktop.contracts import ConfigTemplate, EditorTarget
from app.desktop.facade._snapshot import snapshot
from app.desktop.interface_manager import InterfaceManager
from app.utils.version_policy import resource_version_from_interface


class ConfigFacade:
    """配置域的显式 View API。"""

    def __init__(
        self,
        service: ConfigService,
        interface_path: Callable[[str], Path | None],
    ) -> None:
        self._service = service
        self._interface_path = interface_path

    @property
    def current_config_id(self) -> str:
        return self._service.current_config_id

    def list_configs(self) -> list[dict[str, Any]]:
        return snapshot(self._service.list_configs())

    def get_config(self, config_id: str) -> ConfigItem | None:
        return snapshot(self._service.get_config(config_id))

    def get_current_config(self) -> ConfigItem:
        return snapshot(self._service.get_current_config())

    def rename_config(self, config_id: str, new_name: str) -> bool:
        return self._service.can_manage_configs() and self._service.rename_config(
            config_id, new_name
        )

    @property
    def target(self) -> EditorTarget:
        return self._service.target

    def template(self, bundle: str) -> ConfigTemplate | None:
        """Preview an inactive bundle without changing the editor or its language."""
        try:
            path = self._interface_path(bundle)
            if not path:
                return None
            data = InterfaceManager().preview_interface(path)
            for section in ("resource", "controller"):
                entries = data.get(section)
                if (
                    not isinstance(entries, list)
                    or not entries
                    or not entries[0].get("name")
                ):
                    return None
            presets = []
            for item in data.get("preset") or ():
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    continue
                key = item["name"].strip()
                if key:
                    presets.append((key, str(item.get("label") or key)))
            return ConfigTemplate(
                bundle, path, resource_version_from_interface(data), tuple(presets)
            )
        except (
            OSError,
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
            ConfigLoadError,
        ):
            return None

    def icon(self, config_id: str) -> str | None:
        try:
            item = self._service.get_config(config_id)
            path = self._interface_path(item.bundle) if item and item.bundle else None
            if not path:
                return None
            icon = InterfaceManager().preview_interface(path).get("icon")
            if isinstance(icon, str) and icon and (path.parent / icon).is_file():
                return str(path.parent / icon)
        except (OSError, KeyError, TypeError, ValueError, ConfigLoadError):
            return None
        return None

    def share(self, config_id: str) -> str:
        from app.core.builtin_task_loader import (
            BuiltinTaskLoader,
            build_effective_interface,
        )
        from app.core.config.interface import InterfaceDocument
        from app.utils.config_share import encode_config_tasks

        config = self._service.get_config(config_id)
        path = self._interface_path(config.bundle) if config and config.bundle else None
        if not path:
            raise ValueError("Missing configuration or resource")
        # Sharing may target an inactive bundle. A missing import could hide a password flag.
        document = InterfaceDocument(path, strict_imports=True)
        interface = build_effective_interface(
            document.get_original_interface(), BuiltinTaskLoader()
        )
        return encode_config_tasks(config, interface=interface)

    def list_bundles(self) -> list[str]:
        return list(self._service.list_bundles())

    def get_bundle(self, bundle_name: str) -> dict[str, Any]:
        return snapshot(self._service.get_bundle(bundle_name))

    def get_current_bundle(self) -> dict[str, Any]:
        return snapshot(self._service.get_current_bundle())

    def get_bundle_info_for_config(self, config: ConfigItem) -> dict[str, str] | None:
        return snapshot(self._service.get_bundle_info_for_config(snapshot(config)))

    def get_bundle_path_for_config(self, config: ConfigItem) -> str:
        return self._service.get_bundle_path_for_config(snapshot(config))
