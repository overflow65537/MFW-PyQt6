"""Controller form. Qt owns focus and visibility, the model owns the selection."""

from typing import Any

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CheckBox,
    ComboBox,
    LineEdit,
    SwitchButton,
    ToolTipPosition,
)

from app.common.config import cfg
from app.common.fluent_tooltip import apply_fluent_tooltip
from app.common.signal_bus import signalBus
from app.presentation.options.controller import ControllerViewModel
from app.presentation.options.controller_help import describe_method
from app.utils.gpu_cache import gpu_cache
from app.widget.path_line_edit import PathLineEdit

from ..option_framework import OptionFormWidget
from .device_finder_widget import DeviceFinderWidget


class ControllerSettingWidget(QWidget):
    description_changed = Signal(str)

    def __init__(self, coordinator, parent=None):
        super().__init__(parent)
        self.model = ControllerViewModel(coordinator.options)
        self.parent_layout = QVBoxLayout(self)
        self.parent_layout.setContentsMargins(0, 0, 0, 0)
        self.resource_setting_widgets = {}
        self._syncing = False
        self.show_hide_option = bool(cfg.get(cfg.show_advanced_startup_options))
        cfg.show_advanced_startup_options.valueChanged.connect(self._advanced_changed)

    @property
    def current_controller_type(self):
        return self.model.profile.kind if self.model.profile else None

    def create_settings(self):
        if self.resource_setting_widgets:
            return
        self._syncing = True
        try:
            self._create_controller_combobox()
            self.option_form = OptionFormWidget()
            self.parent_layout.addWidget(self.option_form)
            self._form_binding = None
            self._create_search_option()
            self._create_gpu_option()
            self._create_agent_timeout_option()
            self._create_agent_embedded_option()
            self._create_custom_option()
            builders = {
                "adb": self._create_adb_children_option,
                "win32": self._create_win32_children_option,
                "gamepad": self._create_gamepad_children_option,
                "playcover": self._create_playcover_children_option,
                "wlroots": self._create_wlroots_children_option,
                "macos": self._create_macos_children_option,
                "custom": self._create_custom_children_option,
                "linux": self._create_linux_children_option,
            }
            for kind in dict.fromkeys(p.kind for p in self.model.profiles):
                builders[kind]()
        finally:
            self._syncing = False
        self._render()

    def _advanced_changed(self, value):
        self.show_hide_option = bool(value)
        if self.resource_setting_widgets:
            self._visibility()

    def _visibility(self):
        self._toggle_children_visible(
            ["agent_timeout", "agent_embedded", "custom", "gpu_combo"],
            self.show_hide_option,
        )
        allowed = self.model.visible_fields(self.show_hide_option)
        for profile in self.model.profiles:
            for name in (*profile.fields, *profile.advanced):
                self._toggle_children_visible((name,), name in allowed)
        self._toggle_children_visible(
            ("search_combo",),
            self.current_controller_type in ("adb", "gamepad", "win32", "macos"),
        )

    def _select(self, index):
        if self._syncing:
            return
        combo = self.resource_setting_widgets["ctrl_combo"]
        if index >= 0 and self.model.select(combo.itemData(index)):
            self._render()
        else:
            with QSignalBlocker(combo):
                combo.setCurrentIndex(combo.findData(self.model.binding.controller))

    def _render(self):
        if not self.model.current:
            return
        profile = self.model.profile
        fields = self.resource_setting_widgets
        self._syncing = True
        try:
            self._visibility()
            binding = self.model.binding
            if binding != self._form_binding:
                options = self.model.options
                schema = options.scoped_form("controller")
                saved = options.get_options().get("controller_options", {})
                values = options.form_values(binding, "controller", saved)
                self.option_form.build_from_structure(schema, values)
                self.option_form.bind_fields(
                    lambda key, value: options.edit(binding, key, value), area="controller"
                )
                self.option_form.setVisible(bool(schema))
                self._form_binding = binding
            combo = fields["ctrl_combo"]
            combo.setCurrentIndex(combo.findData(self.model.binding.controller))
            fields["ctrl_admin_hint"].setVisible(
                bool(profile and profile.requires_admin and not cfg.get(cfg.is_admin))
            )
            description = profile.description if profile else ""
            apply_fluent_tooltip(combo, description)
            self.description_changed.emit(description)
            values = self.model.values()
            device = values.pop("device_name", None) or ""
            for key, value in values.items():
                widget = fields.get("gpu_combo" if key == "gpu" else key)
                if isinstance(widget, (LineEdit, PathLineEdit)):
                    widget.setText(str(value) if value is not None else "")
                elif isinstance(widget, (CheckBox, SwitchButton)):
                    widget.setChecked(bool(value))
                elif isinstance(widget, ComboBox):
                    try:
                        index = widget.findData(int(value))
                    except (TypeError, ValueError):
                        index = widget.findData(value)
                    widget.setCurrentIndex(max(0, index))
            if profile:
                search = fields["search_combo"]
                search.bind(self.model.binding, profile, device)
        finally:
            self._syncing = False

    def _on_child_option_changed(self, key, value):
        if self._syncing:
            return
        ok = self.model.change(key, value)
        if not ok and not isinstance(value, str):
            self._render()
        if ok and key.endswith("_wait_time"):
            edit = self.resource_setting_widgets[key]
            with QSignalBlocker(edit):
                edit.setText(str(int(value)))

    def _on_gpu_option_changed(self, index):
        if not self._syncing:
            self._on_child_option_changed(
                "gpu", self.resource_setting_widgets["gpu_combo"].itemData(index)
            )

    def _on_search_combo_changed(self, name, device):
        if not self._syncing and self.model.current:
            self.model.choose_device(name, device)
            self._render()

    def _on_no_device_found(self, controller_type):
        if not self.model.current:
            return
        message = (
            self.tr(
                "No ADB devices were found. Please check emulator or device connection."
            )
            if controller_type == "adb"
            else self.tr("No desktop windows were found that match the filter.")
        )
        signalBus.info_bar_requested.emit("warning", message)

    def _create_controller_combobox(self):
        """创建控制器类型下拉框"""
        ctrl_label = BodyLabel(self.tr("Controller Type"))
        admin_hint = BodyLabel(
            self.tr("this controller requires admin permission to run")
        )
        admin_hint.setStyleSheet("color: rgb(255, 0, 0); font-weight: bold;")
        admin_hint.setVisible(False)
        self.resource_setting_widgets["ctrl_admin_hint"] = admin_hint

        title_layout = QHBoxLayout()
        title_layout.addWidget(ctrl_label)
        title_layout.addWidget(admin_hint)
        title_layout.addStretch()
        self.parent_layout.addLayout(title_layout)

        ctrl_combo = ComboBox()
        self.resource_setting_widgets["ctrl_combo"] = ctrl_combo

        for profile in self.model.profiles:
            ctrl_combo.addItem(profile.label, profile.icon, userData=profile.name)
        self.parent_layout.addWidget(ctrl_combo)
        ctrl_combo.currentIndexChanged.connect(self._select)

    def _create_search_option(self):
        """创建搜索设备下拉框"""
        search_label = BodyLabel(self.tr("Search Device"))
        self.parent_layout.addWidget(search_label)
        self.resource_setting_widgets["search_combo_label"] = search_label

        search_combo = DeviceFinderWidget(self.model.options.device_search())
        search_combo.combo_box.setPlaceholderText(self.tr("Unknown Device"))
        self.resource_setting_widgets["search_combo"] = search_combo

        search_combo.no_device_found.connect(self._on_no_device_found)
        self.parent_layout.addWidget(search_combo)
        search_combo.selected.connect(self._on_search_combo_changed)

    def _create_agent_timeout_option(self):
        """创建 Agent 启动超时时间输入"""
        timeout_label = BodyLabel(self.tr("Agent Timeout"))
        timeout_edit = LineEdit()
        timeout_validator = QIntValidator(-1, 2147483647, timeout_edit)
        timeout_edit.setValidator(timeout_validator)
        timeout_edit.setPlaceholderText(self.tr("-1 means infinite"))

        timeout_layout = QHBoxLayout()
        timeout_layout.addWidget(timeout_label)
        timeout_layout.addStretch()
        timeout_layout.addWidget(timeout_edit)
        self.parent_layout.addLayout(timeout_layout)

        self.resource_setting_widgets["agent_timeout_label"] = timeout_label
        self.resource_setting_widgets["agent_timeout"] = timeout_edit
        timeout_edit.textChanged.connect(
            lambda text: self._on_child_option_changed("agent_timeout", text)
        )

        self._toggle_children_visible(["agent_timeout"], self.show_hide_option)

    def _create_agent_embedded_option(self):
        """创建 Agent 内置模式开关（展示 interface 默认值，不自动改写 interface）"""
        embedded_label = BodyLabel(self.tr("Embedded Agent Mode"))
        embedded_switch = SwitchButton(self)
        embedded_switch.setOnText(self.tr("On"))
        embedded_switch.setOffText(self.tr("Off"))

        embedded_layout = QHBoxLayout()
        embedded_layout.addWidget(embedded_label)
        embedded_layout.addStretch()
        embedded_layout.addWidget(embedded_switch)
        self.parent_layout.addLayout(embedded_layout)

        self.resource_setting_widgets["agent_embedded_label"] = embedded_label
        self.resource_setting_widgets["agent_embedded"] = embedded_switch
        embedded_switch.checkedChanged.connect(
            lambda value: self._on_child_option_changed("agent_embedded", bool(value))
        )

        self._toggle_children_visible(["agent_embedded"], self.show_hide_option)

    def _create_custom_option(self):
        """创建自定义模块路径输入"""
        self._create_resource_line_edit(
            self.tr("Custom Module Path"),
            "custom",
            lambda text: self._on_child_option_changed("custom", text),
            True,
        )
        self._toggle_children_visible(["custom"], self.show_hide_option)

    def _create_gpu_option(self):
        """创建GPU加速下拉框"""
        gpu_label = BodyLabel(self.tr("GPU Acceleration"))
        self.parent_layout.addWidget(gpu_label)

        gpu_combo = ComboBox()
        self.parent_layout.addWidget(gpu_combo)

        self.resource_setting_widgets["gpu_combo_label"] = gpu_label
        self.resource_setting_widgets["gpu_combo"] = gpu_combo

        gpu_combo.currentIndexChanged.connect(self._on_gpu_option_changed)
        self._populate_gpu_combo_options()
        self._toggle_children_visible(["gpu_combo"], self.show_hide_option)

    def _populate_gpu_combo_options(self):
        combo: ComboBox | None = self.resource_setting_widgets.get("gpu_combo")
        if combo is None:
            return

        combo.blockSignals(True)
        combo.clear()
        combo.addItem(self.tr("Auto"), userData=-1)
        combo.addItem(self.tr("CPU"), userData=-2)

        gpu_info = gpu_cache.get_gpu_info()
        for gpu_id in sorted(gpu_info):
            gpu_name = gpu_info[gpu_id]
            combo.addItem(f"GPU {gpu_id}: {gpu_name}", userData=gpu_id)

        combo.blockSignals(False)

    def _create_resource_line_edit(
        self,
        label_text: str,
        config_key: str,
        change_callback,
        path_lineedit: bool = False,
        placeholder: str = "",
        file_filter: str | None = None,
    ):
        """创建LineEdit组件的通用方法。path_lineedit=True 时使用 PathLineEdit；file_filter 为 None 时采用控件内置跨平台默认。"""
        label = BodyLabel(label_text)
        self.parent_layout.addWidget(label)
        if path_lineedit:
            edit = PathLineEdit(file_filter=file_filter)
        else:
            edit = LineEdit()
        if placeholder:
            edit.setPlaceholderText(placeholder)
        self.parent_layout.addWidget(edit)

        # 存储控件到字典 - 注意这里的键名保持不变，以便在_toggle方法中使用
        self.resource_setting_widgets[f"{config_key}_label"] = label
        self.resource_setting_widgets[config_key] = edit

        # 连接信号
        edit.textChanged.connect(change_callback)

    def _create_resource_combobox(
        self,
        label_text: str,
        config_key: str,
        options: dict,
        change_callback,
        *,
        method_detail_category: str | None = None,
    ):
        """创建ComboBox组件的通用方法

        method_detail_category:
            非空时为标题标签与下拉框设置相同 Fluent tooltip（随当前选项更新），
            取值：win32_input | win32_screencap | adb_screencap | adb_input
        """
        label = BodyLabel(label_text)
        self.parent_layout.addWidget(label)

        combo = ComboBox()

        for display, value in options.items():
            # 若 display 与 value（字符串形式）一致，则只显示 display，避免出现 "Xbox360 Xbox360" 之类的冗余文本
            text = str(display) if str(display) == str(value) else f"{display} {value}"
            combo.addItem(text, userData=value)

        self.parent_layout.addWidget(combo)

        # 存储控件到字典 - 注意这里的键名保持不变，以便在_toggle方法中使用
        self.resource_setting_widgets[f"{config_key}_label"] = label
        self.resource_setting_widgets[config_key] = combo

        if method_detail_category:

            def _on_combo_index_changed(index: int) -> None:
                method_key = self._method_key_for_combo_value(
                    options, combo.itemData(index)
                )
                tip = describe_method(method_detail_category, method_key)
                self._apply_controller_method_tooltips(label, combo, tip)
                change_callback(config_key, combo.itemData(index))

            combo.currentIndexChanged.connect(_on_combo_index_changed)
            _on_combo_index_changed(combo.currentIndex())
        else:
            combo.currentIndexChanged.connect(
                lambda index: change_callback(config_key, combo.itemData(index))
            )

    @staticmethod
    def _method_key_for_combo_value(options: dict[str, Any], raw_value: Any) -> str:
        """根据下拉项 userData 反查选项键名（与 options 中枚举名一致）。"""
        try:
            int_value = int(raw_value)
        except (TypeError, ValueError):
            return ""
        for name, mapped in options.items():
            try:
                if int(mapped) == int_value:
                    return str(name)
            except (TypeError, ValueError):
                continue
        return ""

    def _apply_controller_method_tooltips(
        self, label: BodyLabel, combo: ComboBox, tip: str
    ) -> None:
        apply_fluent_tooltip(
            label,
            tip,
            delay=300,
            position=ToolTipPosition.BOTTOM,
        )
        apply_fluent_tooltip(
            combo,
            tip,
            delay=300,
            position=ToolTipPosition.BOTTOM,
        )

    def _create_adb_children_option(self):
        """创建ADB子选项"""
        # ADB路径
        self._create_resource_line_edit(
            self.tr("ADB Path"),
            "adb_path",
            lambda text: self._on_child_option_changed("adb_path", text),
            True,
        )
        # ADB连接地址
        self._create_resource_line_edit(
            self.tr("ADB Address"),
            "address",
            lambda text: self._on_child_option_changed("address", text),
        )
        # 自动填充模拟器启动数据
        auto_fill_checkbox = CheckBox(self.tr("Auto Fill Emulator Launch Data"))
        self.parent_layout.addWidget(auto_fill_checkbox)
        self.resource_setting_widgets["auto_fill_emulator_launch"] = auto_fill_checkbox
        auto_fill_checkbox.toggled.connect(self._on_auto_fill_emulator_launch_changed)
        # 模拟器路径
        self._create_resource_line_edit(
            self.tr("Emulator Path"),
            "emulator_path",
            lambda text: self._on_child_option_changed("emulator_path", text),
            True,
        )
        # 模拟器参数
        self._create_resource_line_edit(
            self.tr("Emulator Params"),
            "emulator_params",
            lambda text: self._on_child_option_changed("emulator_params", text),
        )
        # 等待模拟器启动时间
        self._create_resource_line_edit(
            self.tr("Wait for Emulator StartUp Time"),
            "adb_wait_time",
            lambda text: self._on_child_option_changed("adb_wait_time", text),
            placeholder="0",
        )
        # adb_wait_time: 必须为非负整数（允许 0）
        wait_time_edit = self.resource_setting_widgets.get("adb_wait_time")
        if isinstance(wait_time_edit, LineEdit):
            wait_time_edit.setValidator(QIntValidator(0, 2147483647, wait_time_edit))

        # 截图方式
        self._create_resource_combobox(
            self.tr("Screencap Method"),
            "screencap_methods",
            self.model.methods["screencap_methods"],
            self._on_child_option_changed,
            method_detail_category="adb_screencap",
        )

        # 输入方式
        self._create_resource_combobox(
            self.tr("Input Method"),
            "input_methods",
            self.model.methods["input_methods"],
            self._on_child_option_changed,
            method_detail_category="adb_input",
        )

        # 特殊配置
        self._create_resource_line_edit(
            self.tr("Special Config"),
            "config",
            lambda text: self._on_child_option_changed("config", text),
        )

    def _create_win32_children_option(self):
        """创建Win32子选项"""
        # HWND
        self._create_resource_line_edit(
            "HWND",
            "hwnd",
            lambda text: self._on_child_option_changed("hwnd", text),
        )
        # 程序路径
        self._create_resource_line_edit(
            self.tr("Program Path"),
            "program_path",
            lambda text: self._on_child_option_changed("program_path", text),
            True,
        )
        # 程序参数
        self._create_resource_line_edit(
            self.tr("Program Params"),
            "program_params",
            lambda text: self._on_child_option_changed("program_params", text),
        )
        # 等待启动时间
        self._create_resource_line_edit(
            self.tr("Wait for Launch Time"),
            "win32_wait_time",
            lambda text: self._on_child_option_changed("win32_wait_time", text),
            placeholder="0",
        )
        # win32_wait_time: 必须为非负整数（允许 0）
        wait_time_edit = self.resource_setting_widgets.get("win32_wait_time")
        if isinstance(wait_time_edit, LineEdit):
            wait_time_edit.setValidator(QIntValidator(0, 2147483647, wait_time_edit))

        # 延迟绑定（MaaFw 6.0）：空句柄连接，由 pipeline 的 BindTarget 绑定窗口
        deferred_label = BodyLabel(self.tr("Deferred window bind (BindTarget)"))
        deferred_switch = SwitchButton(self)
        deferred_switch.setOnText(self.tr("On"))
        deferred_switch.setOffText(self.tr("Off"))
        deferred_layout = QHBoxLayout()
        deferred_layout.addWidget(deferred_label)
        deferred_layout.addStretch()
        deferred_layout.addWidget(deferred_switch)
        self.parent_layout.addLayout(deferred_layout)
        self.resource_setting_widgets["win32_deferred_bind_label"] = deferred_label
        self.resource_setting_widgets["win32_deferred_bind"] = deferred_switch
        deferred_switch.checkedChanged.connect(
            lambda checked: self._on_child_option_changed(
                "win32_deferred_bind", bool(checked)
            )
        )

        # 鼠标输入方式
        self._create_resource_combobox(
            self.tr("Mouse Input Method"),
            "mouse_input_methods",
            self.model.methods["mouse_input_methods"],
            self._on_child_option_changed,
            method_detail_category="win32_input",
        )
        # 键盘输入方式
        self._create_resource_combobox(
            self.tr("Keyboard Input Method"),
            "keyboard_input_methods",
            self.model.methods["mouse_input_methods"],
            self._on_child_option_changed,
            method_detail_category="win32_input",
        )

        # 截图方式
        self._create_resource_combobox(
            self.tr("Screencap Method"),
            "win32_screencap_methods",
            self.model.methods["win32_screencap_methods"],
            self._on_child_option_changed,
            method_detail_category="win32_screencap",
        )

    def _create_gamepad_children_option(self):
        """创建Gamepad子选项（类似 Win32，但使用 gamepad_type 替代鼠标/键盘输入方式）"""
        # HWND
        self._create_resource_line_edit(
            "HWND",
            "gamepad_hwnd",
            lambda text: self._on_child_option_changed("gamepad_hwnd", text),
        )
        # 程序路径
        self._create_resource_line_edit(
            self.tr("Program Path"),
            "gamepad_program_path",
            lambda text: self._on_child_option_changed("gamepad_program_path", text),
            True,
        )
        # 程序参数
        self._create_resource_line_edit(
            self.tr("Program Params"),
            "gamepad_program_params",
            lambda text: self._on_child_option_changed("gamepad_program_params", text),
        )
        # 等待启动时间
        self._create_resource_line_edit(
            self.tr("Wait for Launch Time"),
            "gamepad_wait_time",
            lambda text: self._on_child_option_changed("gamepad_wait_time", text),
            placeholder="0",
        )
        wait_time_edit = self.resource_setting_widgets.get("gamepad_wait_time")
        if isinstance(wait_time_edit, LineEdit):
            wait_time_edit.setValidator(QIntValidator(0, 2147483647, wait_time_edit))

        # 手柄类型
        self._create_resource_combobox(
            self.tr("Gamepad Type"),
            "gamepad_type",
            self.model.methods["gamepad_type"],
            self._on_child_option_changed,
        )

    def _create_playcover_children_option(self):
        """创建PlayCover子选项"""
        # Address
        self._create_resource_line_edit(
            self.tr("Address"),
            "playcover_address",
            lambda text: self._on_child_option_changed("playcover_address", text),
            placeholder="host:port",
        )

    def _create_wlroots_children_option(self):
        """创建 WlRoots 子选项"""
        self._create_resource_line_edit(
            self.tr("Wayland Socket Path"),
            "wlroots_socket_path",
            lambda text: self._on_child_option_changed("wlroots_socket_path", text),
            placeholder="/path/to/wayland-0",
        )

    def _create_custom_children_option(self):
        """创建 Custom 控制器子选项（信任闸门）"""
        trust_label = BodyLabel(self.tr("Trust and load custom controller library"))
        trust_switch = SwitchButton(self)
        trust_switch.setOnText(self.tr("On"))
        trust_switch.setOffText(self.tr("Off"))
        trust_layout = QHBoxLayout()
        trust_layout.addWidget(trust_label)
        trust_layout.addStretch()
        trust_layout.addWidget(trust_switch)
        self.parent_layout.addLayout(trust_layout)
        self.resource_setting_widgets["trust_custom_controller_label"] = trust_label
        self.resource_setting_widgets["trust_custom_controller"] = trust_switch
        trust_switch.checkedChanged.connect(
            lambda checked: self._on_child_option_changed(
                "trust_custom_controller", bool(checked)
            )
        )

    def _create_linux_children_option(self):
        """创建 Linux 控制器子选项"""
        self._create_resource_line_edit(
            self.tr("Wlr/ExtImage Wayland Socket Path"),
            "linux_wlr_socket_path",
            lambda text: self._on_child_option_changed("linux_wlr_socket_path", text),
            placeholder="/run/user/1000/wayland-0",
        )
        self._create_resource_line_edit(
            self.tr("Weston Socket Path"),
            "linux_weston_socket_path",
            lambda text: self._on_child_option_changed(
                "linux_weston_socket_path", text
            ),
            placeholder="/run/user/1000/wayland-0",
        )
        vk_label = BodyLabel(self.tr("Use Win32 VK Key Codes"))
        vk_switch = SwitchButton(self)
        vk_switch.setOnText(self.tr("On"))
        vk_switch.setOffText(self.tr("Off"))
        vk_layout = QHBoxLayout()
        vk_layout.addWidget(vk_label)
        vk_layout.addStretch()
        vk_layout.addWidget(vk_switch)
        self.parent_layout.addLayout(vk_layout)
        self.resource_setting_widgets["use_win32_vk_code_label"] = vk_label
        self.resource_setting_widgets["use_win32_vk_code"] = vk_switch
        vk_switch.checkedChanged.connect(
            lambda checked: self._on_child_option_changed(
                "use_win32_vk_code", bool(checked)
            )
        )

    def _create_macos_children_option(self):
        """创建 MacOS 子选项"""
        self._create_resource_line_edit(
            self.tr("Window ID"),
            "macos_window_id",
            lambda text: self._on_child_option_changed("macos_window_id", text),
        )
        self._create_resource_line_edit(
            self.tr("Program Path"),
            "macos_program_path",
            lambda text: self._on_child_option_changed("macos_program_path", text),
            True,
        )
        self._create_resource_line_edit(
            self.tr("Program Params"),
            "macos_program_params",
            lambda text: self._on_child_option_changed("macos_program_params", text),
        )
        self._create_resource_line_edit(
            self.tr("Wait for Launch Time"),
            "macos_wait_time",
            lambda text: self._on_child_option_changed("macos_wait_time", text),
            placeholder="0",
        )
        wait_time_edit = self.resource_setting_widgets.get("macos_wait_time")
        if isinstance(wait_time_edit, LineEdit):
            wait_time_edit.setValidator(QIntValidator(0, 2147483647, wait_time_edit))
        self._create_resource_combobox(
            self.tr("Screencap Method"),
            "macos_screencap_methods",
            self.model.methods["macos_screencap_methods"],
            self._on_child_option_changed,
        )
        self._create_resource_combobox(
            self.tr("Input Method"),
            "macos_input_methods",
            self.model.methods["macos_input_methods"],
            self._on_child_option_changed,
        )

    def _on_auto_fill_emulator_launch_changed(self, checked: bool):
        if self._syncing:
            return
        self._on_child_option_changed("auto_fill_emulator_launch", bool(checked))

    def _toggle_children_visible(self, option_list, visible: bool):
        for widget_name in option_list:
            # 显示/隐藏标签和控件
            for suffix in ["_label", ""]:
                full_name = f"{widget_name}{suffix}"
                if full_name in self.resource_setting_widgets:
                    self.resource_setting_widgets[full_name].setVisible(visible)
