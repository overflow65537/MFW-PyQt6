"""Install the same translations for startup dialogs and the main window."""

from PySide6.QtCore import QCoreApplication, QTranslator
from qfluentwidgets import FluentTranslator

from app.common.config import Language
from app.utils.install_paths import resolve_app_i18n_dir
from app.utils.logger import logger

_CATALOGS = {
    Language.CHINESE_SIMPLIFIED: "i18n.zh_CN.qm",
    Language.CHINESE_TRADITIONAL: "i18n.zh_TW.qm",
    Language.JAPANESE: "i18n.ja_JP.qm",
}


def install_translations(app: QCoreApplication, language: Language) -> None:
    """Parent translators to the application so they outlive every window."""
    try:
        from app.resources import app_rc  # noqa: F401
    except ImportError:
        logger.debug("未编译 Qt 资源，将尝试从 app/i18n 加载翻译")

    app.installTranslator(FluentTranslator(language.value, parent=app))
    name = _CATALOGS.get(language)
    if name is None:
        return  # English uses the source strings.

    messages = QTranslator(app)
    for source in (f":/i18n/{name}", str(resolve_app_i18n_dir() / name)):
        if messages.load(source):
            app.installTranslator(messages)
            logger.debug("已加载 UI 翻译: %s", source)
            return
    logger.warning("未找到界面翻译 %s，使用英文", name)
