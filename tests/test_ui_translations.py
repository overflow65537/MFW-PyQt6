"""Check the runtime context, not just whether a source occurs in a catalog."""

import ast
from pathlib import Path
from string import Formatter
from xml.etree import ElementTree

import pytest
from PySide6.QtCore import QDate, QDateTime, QTime, QTranslator
from PySide6.QtWidgets import QApplication

from app.common.config import Language, cfg
from app.common.translations import install_translations
from app.utils.startup_dialog import StartupDialogManager
from app.view.schedule_interface.form import ScheduleDateTimeInput

APP = Path(__file__).resolve().parents[1] / "app"
# These wrappers intentionally keep the context used before the services moved.
WRAPPERS = {
    "desktop/notifications.py": "TaskFlowRunner",
    "desktop/post_actions.py": "TaskFlowRunner",
    "desktop/runtime_context.py": "TaskFlowRunner",
    "utils/network_error_helper.py": "",
}


def literal(expr):
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        left, right = literal(expr.left), literal(expr.right)
        if left is not None and right is not None:
            return left + right
    return None


def messages(node, wrapper, context=None):
    if isinstance(node, ast.ClassDef):
        context = node.name
    if isinstance(node, ast.Call) and node.args:
        match ast.unparse(node.func):
            case "self.tr":
                yield context, literal(node.args[0])
            case "tr":
                yield wrapper, literal(node.args[0])
            case "QCoreApplication.translate" | "QApplication.translate":
                yield literal(node.args[0]), literal(node.args[1])
    for child in ast.iter_child_nodes(node):
        yield from messages(child, wrapper, context)


@pytest.fixture(scope="module")
def sources():
    active = set()
    for path in APP.rglob("*.py"):
        if path.name == "app_rc.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        wrapper = WRAPPERS.get(path.relative_to(APP).as_posix())
        active.update(key for key in messages(tree, wrapper) if None not in key)
    assert ("DesktopPages", "Schedule") in active
    assert ("TaskFlowRunner", "Task Flow Started") in active
    assert ("ConfigService", "Could not activate the new configuration.") in active
    return active


def fields(text):
    return sorted(name for _, name, _, _ in Formatter().parse(text) if name is not None)


@pytest.mark.parametrize("locale", ["zh_CN", "zh_TW", "ja_JP"])
def test_translated_contexts_preserve_placeholders(sources, locale):
    catalog = ElementTree.parse(APP / "i18n" / f"i18n.{locale}.ts")
    translated = {}
    for context in catalog.findall("context"):
        name = context.findtext("name")
        for message in context.findall("message"):
            translation = message.find("translation")
            if (
                translation is not None
                and translation.text
                and not translation.get("type")
            ):
                translated[name, message.findtext("source")] = translation.text
    assert not (sources - translated.keys())
    for key in sorted(sources):
        assert fields(key[1]) == fields(translated[key]), key


@pytest.mark.parametrize(
    ("language", "title"),
    [
        (Language.ENGLISH, "Deprecated startup arguments"),
        (Language.CHINESE_SIMPLIFIED, "启动参数已弃用"),
        (Language.CHINESE_TRADITIONAL, "啟動參數已棄用"),
        (Language.JAPANESE, "廃止予定の起動引数"),
    ],
)
def test_startup_dialog_uses_application_translations(monkeypatch, language, title):
    app = QApplication.instance() or QApplication([])
    original = set(app.findChildren(QTranslator))
    shown = {}
    manager = StartupDialogManager()
    monkeypatch.setattr(manager, "show_custom", lambda **kw: shown.update(kw))
    try:
        install_translations(app, language)
        manager.show_deprecated_cli(["--config-id example"])
        assert shown["title"] == title
        assert "--config-id example" in shown["detail"]
    finally:
        for translator in set(app.findChildren(QTranslator)) - original:
            app.removeTranslator(translator)
            translator.deleteLater()


@pytest.mark.parametrize("language", list(Language))
def test_schedule_picker_uses_the_ui_language_and_keeps_calendar_fields(
    monkeypatch, language
):
    app = QApplication.instance() or QApplication([])
    original = set(app.findChildren(QTranslator))
    get = cfg.get
    monkeypatch.setattr(
        cfg, "get", lambda key: language if key is cfg.language else get(key)
    )
    picker = None
    try:
        install_translations(app, language)
        picker = ScheduleDateTimeInput()
        picker.show()
        picker.setDateTime(QDateTime(QDate(2032, 2, 29), QTime(23, 58)))
        assert picker.dateTime().isoformat() == "2032-02-29T23:58:00"
        if language == Language.ENGLISH:
            assert picker.date_picker.value() == ["February", "29", "2032"]
        else:
            assert picker.date_picker.value() == ["2032年", "2月", "29日"]
    finally:
        if picker is not None:
            picker.hide()
            picker.deleteLater()
        for translator in set(app.findChildren(QTranslator)) - original:
            app.removeTranslator(translator)
            translator.deleteLater()
