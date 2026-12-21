from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

LANGUAGES = ("zh_CN", "zh_TW", "ja_JP")
I18N_DIR = Path(__file__).resolve().parent.parent / "app" / "i18n"


def _context(language: str, name: str) -> ET.Element:
    root = ET.parse(I18N_DIR / f"i18n.{language}.ts").getroot()
    for context in root.findall("context"):
        if context.findtext("name") == name:
            return context
    raise AssertionError(f"context {name} not found in {language}")


@pytest.mark.parametrize("language", LANGUAGES)
def test_run_rule_widget_context_is_fully_translated(language):
    context = _context(language, "RunRuleConfigWidget")
    messages = context.findall("message")
    assert len(messages) == 74
    for message in messages:
        source = message.findtext("source") or ""
        translation = message.findtext("translation") or ""
        assert translation.strip(), f"{language}: empty translation for {source!r}"
        assert source.count("{}") == translation.count("{}"), (
            f"{language}: placeholder mismatch for {source!r}"
        )
        assert translation != source, f"{language}: untranslated {source!r}"


@pytest.mark.parametrize("language", LANGUAGES)
def test_new_task_flow_messages_and_tab_title_are_translated(language):
    flow_sources = {
        m.findtext("source"): m.findtext("translation")
        for m in _context(language, "TaskFlowRunner").findall("message")
    }
    for source in (
        "Run rule for task '{}' is invalid ({}); running without restriction.",
        "Run rule skipped task '{}': {}",
    ):
        assert flow_sources.get(source), f"{language}: missing {source!r}"

    option_sources = {
        m.findtext("source"): m.findtext("translation")
        for m in _context(language, "OptionWidget").findall("message")
    }
    assert option_sources.get("Run Rules"), f"{language}: missing Run Rules tab title"


@pytest.mark.parametrize("language", LANGUAGES)
def test_old_speedrun_widget_context_is_removed(language):
    root = ET.parse(I18N_DIR / f"i18n.{language}.ts").getroot()
    names = {context.findtext("name") for context in root.findall("context")}
    assert "SpeedrunConfigWidget" not in names
    assert "RunRuleConfigWidget" in names
