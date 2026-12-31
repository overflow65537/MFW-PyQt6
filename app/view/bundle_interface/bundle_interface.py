from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QListWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    ListWidget,
    ScrollArea,
    TogglePushButton,
    TransparentPushButton,
)
from qfluentwidgets import FluentIcon as FIF

from app.common.config import cfg
from app.common.fluent_tooltip import apply_fluent_tooltip
from app.common.signal_bus import signalBus
from app.desktop.coordinator import ServiceCoordinator
from app.presentation.bundles import BundleViewModel
from app.presentation.updates import cdk_message
from app.utils.version_policy import version_disallows_auto_update
from app.view.bundle_interface.add_bundle import AddBundleDialog
from app.view.bundle_interface.details import BundleDetailWidget, BundleDialogs
from app.view.bundle_interface.rows import BundleListItem
from app.widget.motion import CONTENT_MS, Transition
from app.widget.visual import ActionButton, PanelCard, SectionTitle, accent, alpha


class _DetailPanel(PanelCard):
    def __init__(self):
        super().__init__()
        self.selection = Transition(self)
        self.key = None

    def bind(self, key):
        if self.key != key:
            self.key = key
            self.selection.to(1 if key else 0, CONTENT_MS, start=0)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.selection.value:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(alpha(accent(), self.selection.value * 0.42), 1))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)


class BundleInterface(QWidget):
    """Keep selection across updates and rebuild only on catalog changes."""

    def __init__(self, service_coordinator: ServiceCoordinator, parent=None):
        super().__init__(parent)
        self.setObjectName("BundleInterface")
        self.services = service_coordinator
        self.model = BundleViewModel(service_coordinator, self)
        self.dialogs = BundleDialogs(self, self.model.catalog)
        layout = QHBoxLayout(self)
        self._init_list_panel(self)
        self._init_detail_panel(self)
        layout.addWidget(self.list_panel, 3)
        layout.addWidget(self.detail_panel, 7)
        self._retranslate_ui()
        self.list_widget.currentItemChanged.connect(self._select)
        self.add_bundle_button.clicked.connect(self._add)
        self.update_all_button.clicked.connect(self.model.update_all)
        self.auto_update_switch.toggled.connect(self._auto_update_changed)
        self.license_button.clicked.connect(self._license)
        self.welcome_button.clicked.connect(self._welcome)
        self.model.progress.connect(self._render_updates)
        self.model.notice.connect(signalBus.info_bar_requested)
        self.model.reset.connect(self._render)
        self.model.selected.connect(self._show_selection)
        service_coordinator.view_signals.config_changed.connect(self._policy)
        self._render()

    def _init_list_panel(self, parent):
        """初始化左侧列表面板（带标题和卡片）"""

        # 列表面板容器
        self.list_panel = QWidget(parent)
        list_panel_layout = QVBoxLayout(self.list_panel)

        # 标题布局
        self.list_title_layout = QHBoxLayout()
        self.list_title_layout.setContentsMargins(0, 0, 2, 0)

        # 标题
        self.list_title = SectionTitle()
        self.list_title.setStyleSheet("font-size: 20px;")
        self.list_title.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.list_title_layout.addWidget(self.list_title)

        # 自动更新开关按钮
        self.auto_update_switch = TogglePushButton(parent)
        self.auto_update_switch.setIcon(FIF.UPDATE)
        self.auto_update_switch.setText(self.tr("Auto Update"))
        apply_fluent_tooltip(
            self.auto_update_switch,
            self.tr("Auto Update"),
        )
        # 从配置读取自动更新状态

        self.list_title_layout.addWidget(self.auto_update_switch)

        # 添加bundle按钮
        self.add_bundle_button = ActionButton(FIF.FOLDER_ADD, parent)
        apply_fluent_tooltip(
            self.add_bundle_button,
            self.tr("Add Bundle"),
        )
        self.list_title_layout.addWidget(self.add_bundle_button)

        # 更新所有bundle按钮
        self.update_all_button = ActionButton(FIF.SYNC, parent)
        apply_fluent_tooltip(self.update_all_button, self.tr("Update All Bundles"))
        self.list_title_layout.addWidget(self.update_all_button)

        list_panel_layout.addLayout(self.list_title_layout)

        # 列表卡片
        self.list_card = PanelCard()
        self.list_card.setClickEnabled(False)
        self.list_card.setBorderRadius(8)
        list_card_layout = QVBoxLayout(self.list_card)

        # 列表组件
        self.list_widget = ListWidget(self.list_card)
        list_card_layout.addWidget(self.list_widget)

        list_panel_layout.addWidget(self.list_card)

    def _init_detail_panel(self, parent):
        """初始化右侧详情面板（带标题和卡片）"""

        # 详情面板容器
        self.detail_panel = QWidget(parent)
        detail_panel_layout = QVBoxLayout(self.detail_panel)

        # 标题布局
        self.detail_title_layout = QHBoxLayout()

        # 标题
        self.detail_title = SectionTitle()
        self.detail_title.setStyleSheet("font-size: 20px;")
        self.detail_title.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.detail_title_layout.addWidget(self.detail_title)

        detail_panel_layout.addLayout(self.detail_title_layout)

        # 详情卡片
        self.detail_card = _DetailPanel()
        self.detail_card.setClickEnabled(False)
        self.detail_card.setBorderRadius(8)
        detail_card_layout = QVBoxLayout(self.detail_card)

        # 滚动区域
        self.scroll_area = ScrollArea(self.detail_card)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        # 设置滚动区域透明背景和边框
        self.scroll_area.setStyleSheet("background: transparent; border: none;")

        self.detail_widget = QWidget()
        # 设置透明背景和边框
        self.detail_widget.setStyleSheet("background: transparent; border: none;")
        self.detail_layout = QVBoxLayout(self.detail_widget)

        # 默认提示
        self.default_label = BodyLabel(
            self.tr("Please select a Bundle from the left"), self.detail_widget
        )
        self.default_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.default_label.setStyleSheet("font-size: 16px; color: gray; padding: 40px;")
        self.detail_layout.addWidget(self.default_label)
        self.detail_layout.addStretch()
        self.detail = None

        self.scroll_area.setWidget(self.detail_widget)
        detail_card_layout.addWidget(self.scroll_area)

        # 许可证 / 欢迎信息按钮（位于滚动区域下方，靠右）
        self.license_button = TransparentPushButton(
            self.tr("License"), self.detail_card, FIF.CERTIFICATE
        )
        self.license_button.setFixedHeight(36)

        self.welcome_button = TransparentPushButton(
            self.tr("Welcome"), self.detail_card, FIF.INFO
        )
        self.welcome_button.setFixedHeight(36)

        bottom_button_layout = QHBoxLayout()
        bottom_button_layout.addStretch()
        bottom_button_layout.addWidget(self.welcome_button)
        bottom_button_layout.addWidget(self.license_button)
        detail_card_layout.addLayout(bottom_button_layout)

        detail_panel_layout.addWidget(self.detail_card)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate_ui()
            self._policy()
        super().changeEvent(event)

    def _retranslate_ui(self) -> None:
        """刷新资源包页静态文案。"""
        self.list_title.setText(self.tr("Bundle List"))
        self.detail_title.setText(self.tr("Bundle Details"))
        self.auto_update_switch.setText(self.tr("Auto Update"))
        if self.auto_update_switch.isEnabled():
            self.auto_update_switch.setToolTip(self.tr("Auto Update"))
        apply_fluent_tooltip(self.add_bundle_button, self.tr("Add Bundle"))
        apply_fluent_tooltip(self.update_all_button, self.tr("Update All Bundles"))
        self.default_label.setText(self.tr("Please select a Bundle from the left"))
        self.license_button.setText(self.tr("License"))
        self.welcome_button.setText(self.tr("Welcome"))

    def _policy(self):
        enabled = self.model.catalog.enabled
        version = str(self.services.tasks.interface.get("version") or "")
        restricted = version_disallows_auto_update(version)
        with QSignalBlocker(self.auto_update_switch):
            self.auto_update_switch.setChecked(bool(cfg.get(cfg.bundle_auto_update)))
        self.auto_update_switch.setEnabled(enabled and not restricted)
        self.auto_update_switch.setToolTip(
            self.tr(
                "Auto update is disabled for CI/Alpha resource versions. Please update manually."
            )
            if restricted
            else self.tr("Auto Update")
        )
        self.add_bundle_button.setEnabled(enabled)

    def _auto_update_changed(self, checked):
        old = cfg.get(cfg.bundle_auto_update)
        if self.auto_update_switch.isEnabled():
            try:
                cfg.set(cfg.bundle_auto_update, checked)
            except (ValueError, OSError, RuntimeError) as exc:
                cfg.set(cfg.bundle_auto_update, old, save=False)
                signalBus.info_bar_requested.emit("error", str(exc))
        self._policy()

    def _render(self):
        self._policy()
        self.rows = {}
        with QSignalBlocker(self.list_widget):
            self.list_widget.clear()
            for entry in self.model.entries.values():
                row = BundleListItem(
                    entry.title, entry.version or self.tr("Unknown version"), entry.icon
                )
                self._bind_row(row, entry)
                item = QListWidgetItem(self.list_widget)
                item.setSizeHint(QSize(0, 64))
                item.setData(Qt.ItemDataRole.UserRole, entry.key)
                self.list_widget.setItemWidget(item, row)
                self.rows[entry.key] = row
        self._render_updates()
        self._show_selection()

    def _bind_row(self, row, entry):
        def invoke(callback, *args):
            if self.rows.get(entry.key) is row:
                callback(*args)

        row.update_button.clicked.connect(lambda: invoke(self.model.update, entry.key))
        row.update_log_button.clicked.connect(
            lambda: invoke(self.dialogs.show_log, entry)
        )
        row.delete_button.clicked.connect(
            lambda: invoke(self.dialogs.confirm_removal, entry.key)
        )

    def _render_updates(self):
        self.update_all_button.setEnabled(
            bool(self.rows)
            and self.model.catalog.enabled
            and not self.model.queue.bundles
        )
        for key, row in self.rows.items():
            entry = self.model.entries[key]
            row.render_update(self.model.row(entry), valid=bool(entry.interface))
            row.update_latest_version(self.model.latest(entry))
            row.version_label.setToolTip(cdk_message(self.model.cdk_status(entry)))

    def _select(self, item):
        if item:
            self.model.select(item.data(Qt.ItemDataRole.UserRole))

    def _show_selection(self):
        if self.detail:
            self.detail_layout.removeWidget(self.detail)
            self.detail.hide()
            self.detail.deleteLater()
            self.detail = None
        entry = self.model.current
        self.detail_card.bind(entry.key if entry else None)
        for key, row in self.rows.items():
            row.set_selected(key == self.detail_card.key)
        self.default_label.setVisible(not entry)
        self.license_button.setEnabled(bool(entry))
        self.welcome_button.setEnabled(bool(entry))
        if entry:
            with QSignalBlocker(self.list_widget):
                self.list_widget.setCurrentRow(list(self.rows).index(entry.key))
            self.detail = BundleDetailWidget(entry.interface, self.detail_widget)
            self.detail_layout.insertWidget(1, self.detail)

    def _license(self):
        self.dialogs.show_text(self.model.current, welcome=False)

    def _welcome(self):
        self.dialogs.show_text(self.model.current, welcome=True)

    def _add(self):
        if not self.model.catalog.enabled:
            return
        dialog = AddBundleDialog(self.model.catalog, self)
        dialog.imported.connect(self._imported)
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()

    def _imported(self, key):
        self.model.select(key)
        self.model.check(key)
        signalBus.info_bar_requested.emit(
            "success", self.tr("Bundle '{}' added successfully").format(key)
        )
