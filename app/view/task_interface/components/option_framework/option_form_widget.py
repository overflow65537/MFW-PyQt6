"""
选项表单组件
从 form_structure 生成选项表单，包含多个选项项组件
"""

from copy import deepcopy
from typing import Any

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QVBoxLayout, QWidget

from app.desktop.contracts import FormField
from app.utils.logger import logger
from app.view.task_interface.components.option_framework.items import (
    OptionItemBase,
    OptionItemRegistry,
)


class OptionFormWidget(QWidget):
    """
    选项表单组件
    根据 form_structure 动态生成选项表单
    """

    def __init__(self, parent: QWidget | None = None):
        """
        初始化选项表单组件

        :param parent: 父组件
        """
        super().__init__(parent)
        self.option_items: dict[str, OptionItemBase] = {}  # 选项项组件字典
        self.form_structure: dict[str, Any] = {}  # 表单结构

        self._init_ui()

    def _init_ui(self):
        """初始化UI"""
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)

    def build_from_structure(self, form_structure, config=None):
        """Synchronous entry for the small dedicated panels."""
        self.clear()
        self.form_structure = form_structure
        for key, spec in form_structure.items():
            if key != "description" and isinstance(spec, dict):
                self.append_field(key, spec, config)

    def append_field(self, key, spec, config, submit=None):
        """Mount one complete subtree. Its initial values must precede binding."""
        option = dict(spec)
        if "type" not in option:
            option["type"] = "combobox"
            logger.debug(f"选项 {key} 缺失 type，默认作为 combobox 处理")
        item = OptionItemRegistry.create(key, option, self)
        for case, children in option.get("children", {}).items():
            item.add_child_option(case, children)
        self.option_items[key] = item
        self.main_layout.addWidget(item)
        if config:
            self._fill(key, item, config)
        if submit is not None:
            self.bind_fields(submit, items=((key, item),))

    def clear(self):
        """Retire complete field trees before focus leaves their old controls."""
        for item in self.findChildren(OptionItemBase):
            item.blockSignals(True)
        self.option_items.clear()
        self.form_structure = {}
        while self.main_layout.count():
            item = self.main_layout.takeAt(0).widget()
            if item is not None:
                item.hide()
                item.deleteLater()

    def apply_config(self, config: dict[str, Any]):
        for key, item in self.option_items.items():
            self._fill(key, item, config)

    def _fill(self, key, item, config):
        if item.config_type in ("combobox", "switch", "checkbox"):
            for child in item.child_options.values():
                child.hide()
            item.children_wrapper.hide()
        if key in config:
            value = config[key]
            if isinstance(value, dict) and "value" in value:
                item.set_value(value["value"])
                if value.get("branches"):
                    self._apply_children_config(item, value["branches"])
            else:
                item.set_value(value)
        if item.current_value is not None:
            if item.config_type in ("combobox", "switch"):
                item._update_children_visibility(
                    item.current_value, skip_animation=True
                )
            elif item.config_type == "checkbox":
                item._update_children_for_checkbox(skip_animation=True)

    def _apply_children_config(
        self, option_item: "OptionItemBase", children_config: dict[str, Any]
    ):
        """按分支和子选项名恢复预加载的控件，避免隐藏项的默认值覆盖用户配置。"""
        from app.core.utils.active_options import switch_key

        if not isinstance(children_config, dict):
            return
        for branch_value, branch_cfg in children_config.items():
            if not isinstance(branch_cfg, dict):
                continue
            if option_item.config_type == "switch":
                branch_value = switch_key(branch_value)
            for name, payload in branch_cfg.items():
                # 旧分支可能已被移除，不能回退到其他分支的同名控件。
                key = option_item._child_name_map.get((str(branch_value), name))
                child = option_item.child_options.get(key) if key is not None else None
                if child is None or payload is None:
                    continue
                if isinstance(payload, dict) and "value" in payload:
                    child.set_value(payload["value"])
                    if payload.get("branches"):
                        self._apply_children_config(child, payload["branches"])
                elif not isinstance(payload, dict) or child.config_type in (
                    "input",
                    "inputs",
                ):
                    child.set_value(payload)

    def bind_fields(self, submit, *, area="task", items=None):
        """Bind after initial fill. Each signal reports only its own changed input."""

        def bind(item, path):
            previous = deepcopy(item.current_value)
            kind = item.config_type
            secrets = {
                v.get("name", path[-1])
                for v in item.config.get("inputs", [])
                if v.get("password")
            }

            def changed(_key, value):
                nonlocal previous
                if isinstance(value, dict):
                    for name, text in value.items():
                        if name in previous and previous[name] == text:
                            continue
                        field = FormField(path, name, kind, name in secrets, area)
                        if submit(field, text) or kind in ("input", "inputs"):
                            previous[name] = text
                        else:
                            with QSignalBlocker(item):
                                item.set_value(deepcopy(previous))
                    return
                if value == previous and type(value) is type(previous):
                    return
                field = FormField(path, kind=kind, area=area)
                if submit(field, value) or kind == "input":
                    previous = deepcopy(value)
                else:
                    with QSignalBlocker(item):
                        item.set_value(deepcopy(previous))

            item.option_changed.connect(changed)
            for key, child in item.child_options.items():
                case = item.get_option_value_for_child_key(key)
                bind(child, (*path, case, child.config["name"]))

        for key, item in self.option_items.items() if items is None else items:
            bind(item, (key,))
