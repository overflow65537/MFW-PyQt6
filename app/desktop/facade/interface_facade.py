from pathlib import Path
from typing import Any, Callable

from app.core.service.i18n_service import I18nService
from app.desktop.facade._snapshot import snapshot
from app.desktop.interface_manager import InterfaceManager
from app.utils.release_notes import latest_release_note, resolve_project_name


class InterfaceFacade:
    """Interface 配置的只读 View API。"""

    def __init__(
        self,
        manager: InterfaceManager,
        path_provider: Callable[[], Path | str | None],
    ) -> None:
        self._manager = manager
        self._path_provider = path_provider

    @property
    def data(self) -> dict[str, Any]:
        return snapshot(self._manager.get_interface())

    @property
    def path(self) -> Path | str | None:
        return self._path_provider()

    @property
    def directory(self) -> Path:
        path = self.path
        return Path(path).resolve().parent if path else Path.cwd()

    def header_metadata(self) -> dict[str, str]:
        """Avoid copying the task and option trees to display the header."""
        data = self._manager.get_interface()
        return {
            key: str(data.get(key) or "").strip()
            for key in ("description", "version", "icon")
        }

    def latest_note(self) -> tuple[str, str] | None:
        return latest_release_note(resolve_project_name(self._manager.get_interface()))

    def resolve_display_title(self, default_name: str = "ChainFlow Assistant") -> str:
        return self._manager.resolve_display_title(default_name)

    def resolve_display_name(self, default_name: str = "ChainFlow Assistant") -> str:
        return self._manager.resolve_display_name(default_name)

    def preview_interface(
        self,
        interface_path: Path | str,
        language: str | None = None,
    ) -> dict[str, Any]:
        return snapshot(
            self._manager.preview_interface(interface_path, language=language)
        )

    def translate_interface_data(
        self,
        interface_data: dict[str, Any],
        base_dir: Path,
        language: str | None = None,
    ) -> dict[str, Any]:
        """翻译未激活 bundle 的 interface 快照，不改变全局 InterfaceManager。"""
        i18n_service = I18nService(language=language or self._manager.get_language())
        data = snapshot(interface_data)
        i18n_service.load_translations_from_interface(data, base_dir)
        return snapshot(i18n_service.translate_any(data))
