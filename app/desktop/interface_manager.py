"""
Interface 管理器
用于加载和管理 interface 配置文件，并提供国际化支持
"""

import jsonc
from pathlib import Path
from typing import Dict, Any, Optional

from app.common.config import cfg
from app.utils.interface_display import (
    resolve_interface_display_name,
    resolve_interface_display_title,
)
from app.utils.logger import logger
from app.core.service.i18n_service import I18nService
from hotfix_extract import (
    CFA_SETTING_FILENAME,
    apply_cfa_embedded_to_interface,
)

from app.core.config.interface import InterfaceDocument

class InterfaceManager(InterfaceDocument):
    """Interface 管理器（单例模式）"""

    _instance = None
    _translated_interface: Dict[str, Any] = {}
    _original_interface: Dict[str, Any] = {}
    _current_language: str = "zh_cn"
    _interface_path: Optional[Path] = None
    _interface_dir: Path = Path.cwd()
    _file_text_fields = {"contact", "license", "welcome", "description"}

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if not hasattr(self, "_initialized"):
            self._initialized = False


    @classmethod
    def create_isolated(cls, interface_path: Path | str, language: str | None = None) -> InterfaceDocument:
        return InterfaceDocument(interface_path, language or cls()._current_language)

    def current_document(self) -> InterfaceDocument:
        """Keep references to the current document for a synchronous rollback."""
        document = InterfaceDocument.__new__(InterfaceDocument)
        document._interface_path = self._interface_path
        document._interface_dir = self._interface_dir
        document._current_language = self._current_language
        document._i18n_service = self._i18n_service
        document._original_interface = self._original_interface
        document._translated_interface = self._translated_interface
        return document

    def install(self, document: InterfaceDocument) -> None:
        """Adopt a fully parsed document without a second read of mutable files."""
        self._original_interface = document.get_original_interface()
        self._translated_interface = document.get_interface()
        self._interface_path = document._interface_path
        self._interface_dir = document._interface_dir
        self._current_language = document._current_language
        self._i18n_service = document.i18n_service
        self._initialized = True

    def _reset_state(self):
        self._initialized = False
        self._original_interface = {}
        self._translated_interface = {}
        self._interface_path = None
        self._interface_dir = Path.cwd()
        # i18n 服务实例随 interface 生命周期重建
        self._i18n_service = I18nService(language=self._current_language)

    def _normalize_interface_path(
        self, interface_path: Optional[Path | str]
    ) -> Optional[Path]:
        """
        解析 interface 路径:
        - 传入路径优先
        - 其次使用已存在的路径
        - 否则按默认规则搜索项目根目录
        """
        if interface_path:
            return Path(interface_path)
        if self._interface_path:
            return self._interface_path

        interface_path_jsonc = Path.cwd() / "interface.jsonc"
        logger.debug(f"尝试加载: {interface_path_jsonc}")
        if interface_path_jsonc.exists():
            return interface_path_jsonc

        interface_path_json = Path.cwd() / "interface.json"
        logger.debug(f"尝试加载: {interface_path_json}")
        return interface_path_json

    def _detect_language_from_config(self) -> str:
        """根据全局配置推断语言代码"""
        # QLocale.name() 多为 BCP47（如 zh_CN）；旧配置或展示名可能为英文描述
        language_map = {
            "zh_CN": "zh_cn",
            "Chinese (China)": "zh_cn",
            # 繁体界面语言：QLocale 可能为 zh_HK（香港）或 zh_TW（台湾），interface 统一用 zh_tw
            "zh_HK": "zh_tw",
            "Chinese (Hong Kong)": "zh_tw",
            "zh_TW": "zh_tw",
            "Chinese (Taiwan)": "zh_tw",
            "ja_JP": "ja_jp",
            "Japanese (Japan)": "ja_jp",
            "en_US": "en_us",
            "English": "en_us",
        }
        qt_locale = cfg.get(cfg.language)
        locale_name = (
            qt_locale.value.name() if hasattr(qt_locale, "value") else "zh_CN"
        )
        return language_map.get(locale_name, "zh_cn")

    def initialize(
        self,
        interface_path: Optional[Path | str] = None,
        language: Optional[str] = None,
    ):
        """
        初始化 Interface 管理器

        Args:
            interface_path: interface 配置文件路径，默认为项目根目录下的 interface.jsonc 或 interface.json
            language: 语言代码（如 "zh_cn", "en_us", "zh_tw"），默认从配置读取
        """
        desired_path = self._normalize_interface_path(interface_path)
        if language is not None:
            desired_language = language
        elif not self._initialized and self._current_language == "zh_cn":
            # 首次初始化时根据配置自动探测语言
            desired_language = self._detect_language_from_config()
        else:
            # 已有语言设置则沿用
            desired_language = self._current_language

        # 如果已初始化且路径/语言未变，直接返回；否则重置并重新初始化
        if (
            self._initialized
            and desired_path == self._interface_path
            and desired_language == self._current_language
        ):
            return
        if self._initialized:
            self._reset_state()

        self._interface_path = desired_path
        self._interface_dir = desired_path.parent if desired_path else Path.cwd()
        self._current_language = desired_language
        # 更新 i18n 服务语言
        self._i18n_service = I18nService(language=self._current_language)

        # 加载原始 interface 配置
        if self._interface_path is None:
            logger.error("未指定 interface 配置文件路径")
            self._original_interface = {}
            return

        try:
            with open(self._interface_path, "r", encoding="utf-8") as f:
                self._original_interface = jsonc.load(f)
            logger.debug(f"加载配置文件: {self._interface_path}")
        except FileNotFoundError:
            logger.error(f"未找到配置文件: {self._interface_path}")
            self._original_interface = {}
            return
        except jsonc.JSONDecodeError as e:
            logger.error(f"配置文件格式错误: {e}")
            self._original_interface = {}
            return

        self._sync_embedded_from_cfa_setting()

        # 解析 import 字段：加载并合并其他 PI 文件中的 task 和 option
        self._resolve_imports()

        # 设置当前语言
        # 如果未显式传入语言且当前语言为默认值，使用配置推断（兼容旧逻辑）
        if language is None and self._current_language == "zh_cn":
            self._current_language = self._detect_language_from_config()

        # 通过 i18n 服务加载翻译文件并翻译 interface
        self._load_translations()
        self._translate_interface()

        self._initialized = True

    def _sync_embedded_from_cfa_setting(self) -> None:
        """按 CFA_setting.json 同步 agent.embedded 到磁盘与内存中的 interface。"""
        if not self._original_interface or self._interface_path is None:
            return

        bundle_path = self._resolve_cfa_bundle_path()
        changed = apply_cfa_embedded_to_interface(
            self._original_interface, bundle_path
        )
        if not changed:
            return

        try:
            with open(self._interface_path, "w", encoding="utf-8") as file:
                jsonc.dump(
                    self._original_interface,
                    file,
                    indent=4,
                    ensure_ascii=False,
                )
            logger.info(
                "已按 %s 同步 agent.embedded 到 %s",
                CFA_SETTING_FILENAME,
                self._interface_path.name,
            )
        except OSError as exc:
            logger.error(
                "写入 interface 配置失败 %s: %s",
                self._interface_path,
                exc,
            )

    def get_interface(self) -> Dict[str, Any]:
        """
        获取翻译后的 interface 配置

        Returns:
            翻译后的 interface 字典
        """
        if not self._initialized:
            self.initialize()

        return self._translated_interface

    def get_original_interface(self) -> Dict[str, Any]:
        """
        获取原始的 interface 配置

        Returns:
            原始 interface 字典
        """
        return self._original_interface

    def resolve_display_title(self, default_name: str = "ChainFlow Assistant") -> str:
        """解析 interface 在 UI 中展示的标题（含 title / version）。"""
        if not self._initialized:
            self.initialize()

        return resolve_interface_display_title(
            self._translated_interface,
            self._original_interface,
            default_name,
        )

    def resolve_display_name(self, default_name: str = "ChainFlow Assistant") -> str:
        """解析 Dashboard / 设置页等头部展示名称（仅 label 或 name）。"""
        if not self._initialized:
            self.initialize()

        return resolve_interface_display_name(
            self._translated_interface,
            self._original_interface,
            default_name,
        )

    def preview_interface(self, interface_path: Path | str, language: str | None = None) -> dict:
        try:
            doc = InterfaceDocument(interface_path, language or self._current_language)
            return doc.get_interface()
        except (OSError, ValueError) as exc:
            logger.error("预览 interface 失败: %s", exc)
            return {}

    def get_language(self) -> str:
        """
        获取当前语言代码

        Returns:
            当前语言代码，如 "zh_cn", "en_us"
        """
        return self._current_language

    @property
    def i18n_service(self) -> I18nService:
        """已加载 interface 翻译表的 i18n 服务（供 focus/log 等运行时文案翻译）。"""
        return self._i18n_service

    def set_language(self, language: str):
        """
        设置当前语言

        Args:
            language: 语言代码，如 "zh_cn", "en_us"
        """
        if language == self._current_language:
            return

        self._current_language = language
        # 同步到 i18n 服务
        self._i18n_service.language = language

        # 重新加载翻译
        self._load_translations()
        self._translate_interface()

    def refresh(self):
        """刷新翻译（当语言切换时调用）"""
        if not self._original_interface:
            logger.warning("原始 interface 配置为空，无法刷新翻译")
            return

        # 重新翻译
        self._translate_interface()
        logger.info(f"interface 配置翻译已刷新，当前语言: {self._current_language}")

    def reload(
        self,
        interface_path: Optional[Path | str] = None,
        language: Optional[str] = None,
    ):
        """重新加载 interface 配置文件（热更新或路径/语言变更后调用）"""
        logger.info("重新加载 interface 配置文件...")
        desired_path = self._normalize_interface_path(interface_path)
        desired_language = language or self._current_language

        self._reset_state()
        self.initialize(interface_path=desired_path, language=desired_language)

        logger.info("interface 配置文件重新加载完成")


# 全局单例实例
_interface_manager = InterfaceManager()


def get_interface_manager(
    interface_path: Optional[Path | str] = None, language: Optional[str] = None
) -> InterfaceManager:
    """
    获取 Interface 管理器单例实例

    Args:
        interface_path: interface 配置文件路径（可为 json/jsonc）
        language: 语言代码（如 "zh_cn", "en_us", "zh_tw"），默认从配置读取

    Returns:
        InterfaceManager 实例

    Example:
        >>> interface_manager = get_interface_manager("path/to/interface.jsonc", "en_us")
        >>> interface = interface_manager.get_interface()
        >>> print(interface["task"][0]["label"])  # 已翻译的任务标签
    """
    _interface_manager.initialize(interface_path=interface_path, language=language)
    return _interface_manager


def refresh_interface_translation():
    """
    刷新 interface 翻译

    在语言切换后调用此函数，重新翻译 interface 配置

    Example:
        >>> from app.utils.interface_manager import get_interface_manager
        >>> interface_manager = get_interface_manager()
        >>> interface_manager.set_language("en_us")
        >>> refresh_interface_translation()
    """
    _interface_manager.refresh()
