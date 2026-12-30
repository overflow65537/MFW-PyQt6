#   This file is part of MFW-ChainFlow Assistant.

#   MFW-ChainFlow Assistant is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License,
#   or (at your option) any later version.

#   MFW-ChainFlow Assistant is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See
#   the GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with MFW-ChainFlow Assistant. If not, see <https://www.gnu.org/licenses/agpl-3.0.html>.

#   Contact: err.overflow@gmail.com
#   Copyright (C) 2024-2025  MFW-ChainFlow Assistant. All rights reserved.

# This file incorporates work covered by the following copyright and
# permission notice:
#
#     PyQt-Fluent-Widgets Copyright (C) 2023-2025 zhiyiYo
#     https://github.com/zhiyiYo/PyQt-Fluent-Widgets

"""
MFW-ChainFlow Assistant
MFW-ChainFlow Assistant 主界面
原作者:zhiyiYo
修改:overflow65537
"""


import asyncio
import hashlib
import json
import sys
import threading

from collections import OrderedDict
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import (
    QEvent,
    QSize,
    QTimer,
    Qt,
    QPoint,
    QRect,
    QRectF,
    Signal,
)
from PySide6.QtGui import (
    QPainter,
    QColor,
    QPen,
    QPainterPath,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QWidget,
    QVBoxLayout,
)

from qfluentwidgets import (
    BodyLabel,
    NavigationItemPosition,
    SplashScreen,
    InfoBar,
    InfoBarPosition,
    MSFluentWindow,
    IndeterminateProgressRing,
)
from qfluentwidgets import FluentIcon as FIF


from app.view.main_window.appearance import WindowBackground, WindowTheme
from app.view.main_window.geometry import adjust_macos_title_bar, restore_geometry, remember_geometry
from app.view.main_window.navigation import WindowNavigation
from app.view.main_window.tray import WindowTray
from app.view.task_interface.task_interface_logic import TaskInterface
from app.view.monitor_interface import MonitorInterface
from app.view.schedule_interface.schedule_interface import ScheduleInterface
from app.view.dashboard_interface import DashboardInterface
from app.view.setting_interface.setting_interface import (
    SettingInterface,
)
from app.view.test_interface.test_interface import TestInterface
from app.view.bundle_interface.bundle_interface import BundleInterface
from app.common.config import cfg
from app.common.constants import _CONTROLLER_
from app.common.signal_bus import signalBus
from app.utils.asset_paths import DEFAULT_APP_LOGO_FILE, app_logo_icon, resolve_window_icon
from app.utils.hotkey_manager import GlobalHotkeyManager
from app.utils.logger import logger
from app.utils.local_update import path_is_update_archive_readable
from app.desktop.coordinator import ServiceCoordinator
from app.widget.notice_message import NoticeMessageBox, DelayedCloseNoticeMessageBox
from app.desktop.archive_service import ArchiveService
from app.view.main_window.archive import ArchiveDialogController


class TutorialHighlightOverlay(QWidget):
    """覆盖层：突出显示目标控件并附加文字说明。"""

    closed = Signal()

    _HOLE_MARGIN = 6
    _LABEL_MAX_WIDTH = 300

    def __init__(self, parent, target_widget):
        super().__init__(parent)
        self._target_widget = target_widget
        self._highlight_rect = QRect()
        self._instruction_label = BodyLabel(self)
        self._instruction_label.setWordWrap(True)
        self._instruction_label.setStyleSheet(
            "color: white; background: transparent; font-size: 12px;"
        )
        self._instruction_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self._instruction_label.setMargin(4)
        self._instruction_label.setMaximumWidth(self._LABEL_MAX_WIDTH)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowFlags(Qt.WindowType.Widget | Qt.WindowType.FramelessWindowHint)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_message(self, message: str):
        self._instruction_label.setText(message)

    def showEvent(self, event):
        parent = self.parentWidget()
        if parent:
            self.resize(parent.size())
        self.raise_()
        self._update_geometry()
        super().showEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_geometry()

    def _update_geometry(self):
        if not self._target_widget or not self._target_widget.isVisible():
            self._highlight_rect = QRect()
            self._instruction_label.hide()
            self.update()
            return

        global_top_left = self._target_widget.mapToGlobal(QPoint(0, 0))
        top_left = self.mapFromGlobal(global_top_left)
        highlight = QRect(top_left, self._target_widget.size())
        highlight = highlight.adjusted(
            -self._HOLE_MARGIN,
            -self._HOLE_MARGIN,
            self._HOLE_MARGIN,
            self._HOLE_MARGIN,
        )
        self._highlight_rect = highlight
        label_width = min(self._LABEL_MAX_WIDTH, max(highlight.width(), 220))
        label_height = self._instruction_label.sizeHint().height()

        label_x = max(8, min(highlight.left(), self.width() - label_width - 8))
        label_y = highlight.bottom() + 10
        if label_y + label_height > self.height() - 8:
            label_y = highlight.top() - 10 - label_height
        label_y = max(8, label_y)

        self._instruction_label.setGeometry(label_x, label_y, label_width, label_height)
        self._instruction_label.show()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        path.addRect(QRectF(self.rect()))
        if self._highlight_rect.isValid():
            path.addRoundedRect(QRectF(self._highlight_rect), 8, 8)
        painter.fillPath(path, QColor(0, 0, 0, 160))
        if self._highlight_rect.isValid():
            painter.setPen(QPen(QColor(255, 255, 255, 200), 2))
            painter.drawRoundedRect(self._highlight_rect, 8, 8)
        painter.end()

    def mousePressEvent(self, event):
        self.close()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)


@dataclass
class TutorialStep:
    target_getter: Callable[[], QWidget | None]
    message: str
    interface_getter: Callable[[], QWidget | None] | None = None


ENABLE_TEST_INTERFACE_PAGE = cfg.get(cfg.enable_test_interface_page)


class MainWindow(MSFluentWindow):

    _TUTORIAL_PAGE_SWITCH_DELAY_MS = 500

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop | None = None,
        auto_run: bool = False,
        startup_config_id: str | None = None,
        force_enable_test: bool = False,
        startup_command_submitter: Callable[[str | None], Any] | None = None,
    ):
        # 在 super().__init__() 之前初始化可能被 resizeEvent 访问的属性，避免属性不存在错误
        self.background = None
        self.tray = None
        self.appearance = None
        self._tutorial_overlay = None
        self._controller_hint_overlay = None
        self._shutdown_overlay = None
        self._shutdown_indicator = None
        self._shutdown_label = None
        self._shutdown_sub_label = None
        self._shutdown_cleanup_started = False
        self._shutdown_cleanup_completed = False
        self._shutdown_ui_cleanup_completed = False
        self._shutdown_cleanup_thread: threading.Thread | None = None
        self._shutdown_stop_task: asyncio.Task | None = None
        self._allow_window_close = False

        super().__init__()
        self._loop = loop
        self._cli_auto_run = bool(auto_run)
        # 只要 CLI 显式指定了配置，就把后续自动运行绑定到该 ID。自动更新可能
        # 延迟 direct-run；无效 ID 也应拒绝启动，不能回退运行原配置。
        self._cli_run_config_id = (startup_config_id or "").strip() or None
        self._cli_force_enable_test = bool(force_enable_test)
        self._startup_command_submitter = startup_command_submitter
        self._auto_update_thread = None
        self._auto_update_in_progress = False
        self._auto_update_pending_restart = False
        self._pending_auto_run = False
        self._auto_run_scheduled = False  # 标记是否已调度过启动后自动运行，避免重复触发
        self._setting_update_completed = False  # 设置更新是否完成
        self._bundle_update_in_progress = False  # bundle 更新是否正在进行
        self._tutorial_steps: list[TutorialStep] = []
        self._tutorial_index = 0
        self._tutorial_any_step_shown = False
        self._tutorial_pending = False
        # _tutorial_overlay 已在 super().__init__() 之前初始化

        cfg.set(cfg.save_screenshot, False)
        # 高级启动选项（截图/输入方式等）由用户配置持久化，重启后保持生效

        self.appearance = WindowTheme(self)
        self.tray = WindowTray(self)
        self.routes = WindowNavigation(self, super().switchTo)
        self.routes.visited.connect(self._on_user_navigation)

        # 初始化配置管理器
        multi_config_path = Path.cwd() / "config" / "multi_config.json"
        self.service_coordinator = ServiceCoordinator(multi_config_path)

        self._announcement_pending_show = False
        # 多资源适配开启时：公告功能彻底关闭（不加载、不比对、不自动弹窗、无入口）
        self._announcement_enabled = not bool(cfg.get(cfg.multi_resource_adaptation))
        self.archives = ArchiveService(Path.cwd(), self)

        self._init_announcement()

        # 初始化窗口
        self.initWindow()
        self._init_shutdown_overlay()

        self.DashboardInterface = DashboardInterface(
            self.service_coordinator,
            open_task=lambda: self.routes.open("task", user_navigation=True),
            start_task=self._start_tasks_from_dashboard,
            open_monitor=self.routes.open_monitor,
            open_schedule=lambda: self.routes.open("schedule"),
            open_setting=lambda: self.routes.open("setting"),
        )
        self.routes.add("home", self.DashboardInterface, FIF.HOME, self.tr("Home"))

        self.MonitorInterface = MonitorInterface(self.service_coordinator)

        self.TaskInterface = TaskInterface(
            self.service_coordinator,
            preview_feed=self.MonitorInterface.feed,
        )
        self.run_controls = self.TaskInterface.run_controls
        self.archive_dialog = ArchiveDialogController(
            self, self.archives, self.service_coordinator.interface_api,
            self.TaskInterface.snapshot_log_images,
        )
        self.routes.add("task", self.TaskInterface, FIF.CHECKBOX, self.tr("Task"))

        self.routes.add(
            "monitor", self.MonitorInterface,
            FIF.PROJECTOR,
            self.tr("Monitor"),
        )
        self.ScheduleInterface = ScheduleInterface(self.service_coordinator)
        self.routes.add(
            "schedule", self.ScheduleInterface,
            FIF.CALENDAR,
            self.tr("Schedule"),
        )
        enable_test_page = self._cli_force_enable_test or ENABLE_TEST_INTERFACE_PAGE
        if enable_test_page:
            self.TestInterface = TestInterface(self.service_coordinator)
            self.routes.add(
                "test", self.TestInterface,
                FIF.MEGAPHONE,
                self.tr("test_interface"),
            )
        # 总是初始化 BundleInterface，但不添加到导航栏（除非多资源适配已开启）
        try:
            logger.info("初始化 BundleInterface...")
            self.BundleInterface = BundleInterface(self.service_coordinator)
            logger.info("BundleInterface 创建成功")
        except Exception as exc:
            logger.error(f"创建 BundleInterface 失败: {exc}", exc_info=True)
            self.BundleInterface = None

        self.SettingInterface = SettingInterface(
            self.service_coordinator, propagate_direct_run_arg=self._cli_auto_run
        )

        if cfg.get(cfg.multi_resource_adaptation):
            self.routes.show_bundles(self.BundleInterface, self.tr("Bundle"))
        else:
            self.routes.add_announcement(self.tr("Announcement"), self._on_announcement_button_clicked)
        self.routes.add(
            "setting", self.SettingInterface, FIF.SETTING, self.tr("Setting"),
            position=NavigationItemPosition.BOTTOM,
        )
        self.routes.open_initial()

        # 添加导航项
        self.splashScreen.finish()
        self._maybe_show_pending_announcement()

        # 连接公共信号
        self.connectSignalToSlot()

        # 检查是否有待显示的错误信息（配置加载错误等）
        pending_error = self.service_coordinator.get_pending_error_message()
        if pending_error:
            level, message = pending_error
            # 处理国际化：将英文消息转换为可翻译的格式
            translated_message = self._translate_config_error(message)
            signalBus.info_bar_requested.emit(level, translated_message)

        # 检查更新器错误文件（更新器进程写入的单向错误信息）
        self._check_updater_error_file()
        try:
            event_loop = self._loop or asyncio.get_event_loop()
        except RuntimeError:
            event_loop = None
        self._hotkey_manager = GlobalHotkeyManager(event_loop)
        self._hotkey_manager.setup(
            start_factory=self.run_controls.start,
            stop_factory=self.run_controls.stop,
        )
        signalBus.hotkey_shortcuts_changed.connect(self._reload_global_hotkeys)

        # 检测快捷键权限（macOS/Linux）
        self._check_hotkey_permission()
        self._reload_global_hotkeys()
        self._bootstrap_auto_update_and_run()
        self._apply_auto_minimize_on_startup()

        # 程序启动并完成主界面初始化后，如果已开启多资源适配，则执行一次后续操作钩子
        try:
            if cfg.get(cfg.multi_resource_adaptation):
                self.SettingInterface.run_multi_resource_post_enable_tasks()
        except Exception as exc:
            logger.warning(f"运行多资源适配启动钩子失败: {exc}")

        logger.info(" 主界面初始化完成。")
        QTimer.singleShot(0, self.archives, self.archives.cleanup)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange and self.tray is not None:
            self.tray.on_window_state_change()
        super().changeEvent(event)

    def initWindow(self):
        """初始化窗口设置。"""
        self.resize(1170, 760)
        self.setMinimumWidth(1170)
        self.setMinimumHeight(760)
        self.set_title()
        adjust_macos_title_bar(self)

        # 设置图标
        icon_path = self.service_coordinator.tasks.interface.get(
            "icon", DEFAULT_APP_LOGO_FILE
        )
        self.setWindowIcon(resolve_window_icon(str(icon_path)))

        # 创建启动画面
        self.splashScreen = SplashScreen(self.windowIcon(), self)
        self.splashScreen.setIconSize(QSize(106, 106))
        self.splashScreen.raise_()

        restore_geometry(self)
        self.setAcceptDrops(True)
        self.show()
        self.background = WindowBackground(self)
        QApplication.processEvents()
        self.appearance.after_show()

    def _dropped_update_archive_path(self, event) -> Path | None:
        """从拖放事件中取出第一个可读的本地更新压缩包路径。"""
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            return None
        for url in mime.urls():
            if not url.isLocalFile():
                continue
            candidate = Path(url.toLocalFile())
            if candidate.is_file() and path_is_update_archive_readable(candidate):
                return candidate
        return None

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._dropped_update_archive_path(event) is not None:
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if self._dropped_update_archive_path(event) is not None:
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        package = self._dropped_update_archive_path(event)
        if package is None:
            super().dropEvent(event)
            return
        event.acceptProposedAction()
        setting_interface = getattr(self, "SettingInterface", None)
        if setting_interface is None:
            logger.warning("SettingInterface 不存在，无法处理拖入的更新包")
            signalBus.info_bar_requested.emit(
                "error", self.tr("Settings page is not ready, cannot apply update")
            )
            return
        logger.info("收到拖入的更新包: %s", package)
        setting_interface.apply_dropped_update_package(package)

    def switchTo(self, interface: QWidget) -> None:
        """FluentWindow's sidebar entry point."""
        self.routes.open(interface, user_navigation=True)

    def _on_user_navigation(self):
        self._maybe_start_pending_tutorial_on_user_navigation(user_initiated=True)

    def _start_tasks_from_dashboard(self) -> None:
        if self.run_controls.start() is not None:
            self.routes.on_task_start()

    def _translate_config_error(self, message: str) -> str:
        """翻译配置错误消息

        Args:
            message: 英文错误消息

        Returns:
            str: 翻译后的消息
        """
        if "Config load failed, automatically reset to default" in message:
            if "Backup of corrupted config file completed" in message:
                # 提取错误详情
                if "Error details:" in message:
                    error_detail = message.split("Error details:")[-1].strip()
                    base_msg = self.tr(
                        "Config load failed, automatically reset to default. Backup of corrupted config file completed. Error details:"
                    )
                    return f"{base_msg} {error_detail}"
                return self.tr(
                    "Config load failed, automatically reset to default. Backup of corrupted config file completed."
                )
            elif "Failed to backup corrupted config file" in message:
                # 提取错误详情
                if "Error details:" in message:
                    error_detail = message.split("Error details:")[-1].strip()
                    base_msg = self.tr(
                        "Config load failed, automatically reset to default. Failed to backup corrupted config file. Error details:"
                    )
                    return f"{base_msg} {error_detail}"
                return self.tr(
                    "Config load failed, automatically reset to default. Failed to backup corrupted config file."
                )
        elif "Config load failed and error occurred while resetting config" in message:
            error_detail = message.split(":")[-1].strip() if ":" in message else ""
            if error_detail:
                base_msg = self.tr(
                    "Config load failed and error occurred while resetting config:"
                )
                return f"{base_msg} {error_detail}"
            return self.tr(
                "Config load failed and error occurred while resetting config."
            )
        return message

    def _check_updater_error_file(self) -> None:
        """检查并展示更新器进程写入的单向错误信息。"""
        error_path = Path.cwd() / "update" / "update_error.json"
        if not error_path.exists():
            return
        try:
            with open(error_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            error_msg = data.get("error", "Unknown error")
            logger.error("检测到更新器错误: %s", error_msg)
            signalBus.info_bar_requested.emit("error", error_msg)
        except Exception as exc:
            logger.warning("读取更新器错误文件失败: %s", exc)
        finally:
            try:
                error_path.unlink()
                logger.info("已清除更新器错误文件: %s", error_path)
            except Exception as exc:
                logger.warning("清除更新器错误文件失败: %s", exc)

    def connectSignalToSlot(self):
        """连接信号到槽函数。"""
        signalBus.title_changed.connect(self.set_title)
        signalBus.set_window_title.connect(self.setWindowTitle)
        signalBus.info_bar_requested.connect(self.show_info_bar)
        signalBus.update_stopped.connect(self._on_update_stopped_main)
        signalBus.check_auto_run_after_update_cancel.connect(
            self._on_check_auto_run_after_update_cancel
        )
        signalBus.all_updates_completed.connect(self._on_all_updates_completed)
        # focus display 渠道信号
        signalBus.focus_toast.connect(self._on_focus_toast)
        signalBus.focus_notification.connect(self._on_focus_notification)
        signalBus.focus_dialog.connect(self._on_focus_dialog)
        signalBus.focus_modal.connect(self._on_focus_modal)
        self.MonitorInterface.feed.open_requested.connect(self.routes.open_monitor)
        signalBus.controller_setup_hint_requested.connect(
            self._on_controller_setup_hint_requested
        )
        signalBus.desktop_exit_requested.connect(self.close, Qt.ConnectionType.QueuedConnection)
        self.service_coordinator.runtime.set_confirmation_handler(
            self._on_resource_run_confirmation_requested
        )
        signalBus.tutorial_replay_requested.connect(self._replay_tutorial_sequence)
        # 多资源适配启用后，将 BundleInterface 添加到导航栏
        signalBus.multi_resource_adaptation_enabled.connect(
            self._on_multi_resource_adaptation_enabled
        )

    def _resolve_controller_task_row_widget(self) -> QWidget | None:
        """任务列表中「控制器」所在行，用于遮罩框选。"""
        task_interface = getattr(self, "TaskInterface", None)
        task_list = getattr(getattr(task_interface, "task_info", None), "task_list", None)
        if not task_list:
            return None
        for i in range(task_list.count()):
            li = task_list.item(i)
            widget = task_list.itemWidget(li)
            row_item = getattr(widget, "item", None)
            if (
                widget is not None
                and row_item is not None
                and getattr(row_item, "item_id", None) == _CONTROLLER_
            ):
                return widget
        return None

    def _dismiss_controller_hint_overlay(self) -> None:
        overlay = getattr(self, "_controller_hint_overlay", None)
        if overlay is None:
            return
        try:
            overlay.closed.disconnect(self._on_controller_hint_overlay_closed)
        except TypeError:
            pass
        overlay.close()
        self._controller_hint_overlay = None

    def _on_controller_hint_overlay_closed(self) -> None:
        self._controller_hint_overlay = None

    def _controller_setup_hint_message(self, payload: dict) -> str:
        controller_name = str(
            payload.get("controller_display_name")
            or payload.get("controller_name", "")
            or ""
        ).strip()
        if not controller_name:
            controller_name = self.tr("(empty)")

        supported = payload.get("supported_controllers", [])
        if isinstance(supported, str):
            supported_names = [supported.strip()] if supported.strip() else []
        elif isinstance(supported, list):
            supported_names = [
                str(item or "").strip()
                for item in supported
                if str(item or "").strip()
            ]
        else:
            supported_names = []
        supported_text = ", ".join(supported_names) if supported_names else self.tr("(none)")

        return self.tr(
            "Controller information is missing. Verify that {controller} is the expected controller.\nSupported controllers in the current resource: {controllers}"
        ).format(
            controller=controller_name,
            controllers=supported_text,
        )

    def _on_controller_setup_hint_requested(self, payload: dict) -> None:
        """控制器配置未就绪时，复用首次引导同款遮罩指向控制器。"""
        self.routes.open("task")

        def _present_overlay() -> None:
            task_interface = getattr(self, "TaskInterface", None)
            task_list = getattr(getattr(task_interface, "task_info", None), "task_list", None)
            if task_list and hasattr(task_list, "select_item"):
                task_list.select_item(_CONTROLLER_)

            target = self._resolve_controller_task_row_widget()
            task_info = getattr(task_interface, "task_info", None)
            if (not target or not target.isVisible()) and task_info is not None:
                target = task_info

            if not target or not target.isVisible():
                logger.warning("控制器引导遮罩：未找到有效目标控件，已跳过")
                return

            self._dismiss_controller_hint_overlay()
            overlay = TutorialHighlightOverlay(self, target)
            overlay.set_message(self._controller_setup_hint_message(payload))
            overlay.closed.connect(self._on_controller_hint_overlay_closed)
            overlay.show()
            self._controller_hint_overlay = overlay

        QTimer.singleShot(120, _present_overlay)

    def _on_multi_resource_adaptation_enabled(self) -> None:
        """响应设置页开启多资源适配的信号，将 BundleInterface 添加到导航栏。"""
        self._announcement_enabled = False
        self._announcement_pending_show = False
        self._announcement_content = {}
        self._pending_announcement_sections = []
        self._announcement_signature = ""
        self._current_welcome_text = ""
        self.routes.show_bundles(self.BundleInterface, self.tr("Bundle"))

    def _check_hotkey_permission(self):
        """检测全局快捷键权限，如果不可用则禁用设置。"""
        if not getattr(self, "_hotkey_manager", None):
            return

        # 检测权限
        has_permission = self._hotkey_manager.check_permission()

        # 仅在 macOS/Linux 平台且权限不足时禁用设置
        if sys.platform in ("darwin", "linux") and not has_permission:
            logger.warning("全局快捷键权限不足，已禁用快捷键设置")

            # 禁用快捷键设置界面
            self._disable_hotkey_settings()

    def _disable_hotkey_settings(self):
        """禁用快捷键设置界面。"""
        try:
            setting_interface = getattr(self, "SettingInterface", None)
            if setting_interface and hasattr(setting_interface, "start_shortcut_card"):
                # 禁用开始任务快捷键设置
                if hasattr(setting_interface, "start_shortcut_card"):
                    setting_interface.start_shortcut_card.setEnabled(False)
                    setting_interface.start_shortcut_card.lineEdit.setPlaceholderText(
                        self.tr("hotkey disabled due to permission issue")
                    )
                # 禁用停止任务快捷键设置
                if hasattr(setting_interface, "stop_shortcut_card"):
                    setting_interface.stop_shortcut_card.setEnabled(False)
                    setting_interface.stop_shortcut_card.lineEdit.setPlaceholderText(
                        self.tr("hotkey disabled due to permission issue")
                    )
                logger.info("已禁用快捷键设置界面")
        except Exception as exc:
            logger.warning("禁用快捷键设置界面失败: %s", exc)

    def _reload_global_hotkeys(self):
        """配置变更后重新注册全局快捷键。"""
        if getattr(self, "_hotkey_manager", None):
            self._hotkey_manager.reload()

    def _invoke_in_ui(self, func):
        """在 UI 线程异步执行回调。"""
        QTimer.singleShot(0, self, func)

    def _init_announcement(self):
        self._announcement_title = self.tr("Announcement")
        self._announcement_content: Dict[str, str] = {}
        self._announcement_empty_hint = self.tr(
            "There is no announcement at the moment."
        )
        self._pending_announcement_sections: list[tuple[str, str]] = []
        self._announcement_signature = ""
        self._current_welcome_text = ""
        self._current_welcome_md5 = ""

        # 公告功能被禁用时（多资源适配开启），彻底跳过加载/比对/自动弹窗
        if not getattr(self, "_announcement_enabled", True):
            self._announcement_pending_show = False
            return

        self._refresh_announcement_sections()
        # 启动时根据“总公告签名”比对（welcome + resource/announcement/*.md）决定是否自动弹出
        if (
            self._announcement_content
            and self._is_announcement_mismatch()
            and self._is_welcome_announcement_auto_show_permitted()
        ):
            # 公告内容不一致，在界面准备好后弹出对话框
            # 注意：此时不更新配置，只有在用户关闭对话框时才更新
            self._announcement_pending_show = True
        elif self._announcement_content and not self._is_welcome_announcement_auto_show_permitted():
            logger.info("CI 资源版本，跳过 welcome 公告自动弹窗")

    def _compute_text_md5(self, text: str) -> str:
        """计算文本的 MD5（用于 welcome 公告变更判断），为空返回空字符串。"""
        if not text:
            return ""
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    def _get_stored_welcome_md5(self) -> str:
        """读取已保存的 welcome MD5（不做兼容迁移；用于新存储格式）。"""
        raw_value = cfg.get(cfg.announcement) or ""
        if not raw_value:
            return ""

        try:
            parsed = json.loads(raw_value)
        except json.JSONDecodeError:
            return ""

        if isinstance(parsed, dict):
            # 新版：只存 welcome_md5
            welcome_md5 = parsed.get("welcome_md5") or parsed.get("welcomeMd5")
            if isinstance(welcome_md5, str) and welcome_md5:
                return welcome_md5
            return ""

        return ""

    def _get_stored_announcement_signature(self) -> str:
        """读取已保存的“总公告签名”，兼容旧版 welcome-only 格式。"""
        raw_value = cfg.get(cfg.announcement) or ""
        if not raw_value:
            return ""
        try:
            parsed = json.loads(raw_value)
        except json.JSONDecodeError:
            # 旧版：直接存 welcome 文本
            return ""
        if isinstance(parsed, dict):
            sig = parsed.get("sig") or parsed.get("signature")
            return str(sig) if isinstance(sig, str) else ""
        # 旧版 list/tuple 格式不包含总签名
        return ""

    def _compute_announcement_signature(self, sections: list[tuple[str, str]]) -> str:
        """计算公告总内容签名（用于判断是否需要弹窗）。"""
        try:
            payload = json.dumps(
                sections,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        except TypeError:
            payload = repr(sections)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _get_current_announcement_signature(self) -> str:
        return getattr(self, "_announcement_signature", "") or ""

    def _is_announcement_mismatch(self) -> bool:
        """判断当前公告（总内容）是否与已保存记录不一致。"""
        current_sig = self._get_current_announcement_signature()
        if not current_sig:
            return False

        # 本次更新强制弹一次：旧格式没有 welcome_md5，直接判定不一致
        stored_welcome_md5 = self._get_stored_welcome_md5()
        if not stored_welcome_md5:
            return True

        stored_sig = self._get_stored_announcement_signature()
        if stored_sig:
            return stored_sig != current_sig

        # 兼容旧版：仅比较 welcome（使用 MD5，不保存 welcome 原文）
        current_welcome_md5 = getattr(self, "_current_welcome_md5", "") or ""
        if (
            stored_welcome_md5
            and current_welcome_md5
            and stored_welcome_md5 != current_welcome_md5
        ):
            return True

        has_non_welcome_sections = any(
            title != self.tr("Welcome")
            for title, _ in (self._pending_announcement_sections or [])
        )
        return bool(has_non_welcome_sections)

    def _refresh_announcement_sections(self) -> None:
        """重新读取欢迎信息和 resource/announcement.md，更新公告内容。"""
        welcome_content = self.service_coordinator.tasks.interface.get("welcome", "")
        sections: list[tuple[str, str]] = []
        if welcome_content:
            sections.append((self.tr("Welcome"), welcome_content))
        sections.extend(self._load_resource_announcements())
        if sections:
            ordered_content = OrderedDict((title, body) for title, body in sections)
            self.set_announcement_content(self._announcement_title, ordered_content)
        else:
            self.set_announcement_content(self._announcement_title, {})
        self._pending_announcement_sections = sections
        self._announcement_signature = self._compute_announcement_signature(sections)
        self._current_welcome_text = welcome_content
        self._current_welcome_md5 = self._compute_text_md5(welcome_content or "")

    def _load_resource_announcements(self) -> list[tuple[str, str]]:
        """按名称顺序读取 resource/announcement 目录下的 Markdown 文件。"""
        announcement_dir = Path.cwd() / "resource" / "announcement"
        if not announcement_dir.is_dir():
            return []
        sections = []
        for file_path in sorted(announcement_dir.glob("*.md")):
            try:
                raw_text = file_path.read_text(encoding="utf-8")
            except Exception:
                logger.warning("加载公告文件失败: %s", file_path)
                continue
            content = raw_text.strip()
            if not content:
                continue
            title = self._extract_markdown_title(content) or file_path.stem
            sections.append((title, content))
        return sections

    def _extract_markdown_title(self, content: str) -> str | None:
        """从 Markdown 内容中提取第一个标题，作为章节名称。"""
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                title = stripped.lstrip("#").strip()
                if title:
                    return title
        return None

    def _is_welcome_announcement_auto_show_permitted(self) -> bool:
        from app.utils.version_policy import is_welcome_announcement_auto_show_permitted

        interface = self.service_coordinator.tasks.interface
        return is_welcome_announcement_auto_show_permitted(interface=interface)

    def _maybe_show_pending_announcement(self):
        """在主界面完成初始化后延迟展示公告对话框。"""
        # 公告功能被禁用时（多资源适配开启），跳过公告但仍可展示首次教程
        if not getattr(self, "_announcement_enabled", True):
            QTimer.singleShot(0, self._begin_tutorial_after_announcement)
            return
        if not self._is_welcome_announcement_auto_show_permitted():
            self._announcement_pending_show = False
            QTimer.singleShot(0, self._maybe_start_tutorial_for_no_announcement)
            return
        if self._announcement_pending_show:
            self._announcement_pending_show = False
            QTimer.singleShot(
                0, lambda: self._on_announcement_button_clicked(auto_show=True)
            )
        else:
            QTimer.singleShot(0, self._maybe_start_tutorial_for_no_announcement)

    def _maybe_start_tutorial_for_no_announcement(self):
        self._begin_tutorial_after_announcement()

    def _defer_tutorial_until_task_visit(self) -> None:
        """标记待播放教程，等用户主动切换页面后再展示。"""
        if cfg.get(cfg.special_task_tutorial_shown):
            return
        self._tutorial_pending = True

    def _begin_tutorial_after_announcement(self) -> None:
        """公告流程结束后：自动切到任务页并播放教程。"""
        if cfg.get(cfg.special_task_tutorial_shown):
            return
        if self._tutorial_overlay:
            return
        task_interface = getattr(self, "TaskInterface", None)
        if task_interface is not None:
            self.routes.open(task_interface)
        self._tutorial_pending = False
        QTimer.singleShot(
            self._TUTORIAL_PAGE_SWITCH_DELAY_MS, self._start_tutorial_sequence
        )

    def _maybe_start_pending_tutorial_on_user_navigation(
        self, *, user_initiated: bool = False
    ) -> None:
        if not user_initiated:
            return
        if not self._tutorial_pending:
            return
        if cfg.get(cfg.special_task_tutorial_shown):
            self._tutorial_pending = False
            return
        self._tutorial_pending = False
        QTimer.singleShot(
            self._TUTORIAL_PAGE_SWITCH_DELAY_MS, self._start_tutorial_sequence
        )

    def _build_tutorial_steps(self) -> list[TutorialStep]:
        def get_task_interface():
            return getattr(self, "TaskInterface", None)

        def get_monitor_interface():
            return getattr(self, "MonitorInterface", None)

        def get_schedule_interface():
            return getattr(self, "ScheduleInterface", None)

        def get_task_main_area():
            task_interface = get_task_interface()
            return getattr(task_interface, "main_splitter", None)

        def get_config_area():
            task_interface = get_task_interface()
            return getattr(task_interface, "config_selection", None)

        def get_task_area():
            task_interface = get_task_interface()
            return getattr(task_interface, "task_info", None)

        def get_monitor_main_area():
            return get_monitor_interface()

        def get_schedule_main_area():
            schedule = get_schedule_interface()
            return getattr(schedule, "scroll_content", None)

        def get_log_button():
            log_widget = getattr(get_task_interface(), "log_output_widget", None)
            return getattr(log_widget, "generate_log_zip_button", None)

        return [
            TutorialStep(
                target_getter=get_task_main_area,
                message=self.tr(
                    "This is the Task page. Here you can manage configurations, "
                    "set up tasks, and start runs."
                ),
                interface_getter=get_task_interface,
            ),
            TutorialStep(
                target_getter=get_config_area,
                message=self.tr(
                    "This is the configuration area. Each configuration maps to different task sets."
                ),
                interface_getter=get_task_interface,
            ),
            TutorialStep(
                target_getter=get_task_area,
                message=self.tr(
                    "This is the task area. Set the controller and resource configurations first; aside from those two, every task can be dragged to reorder before running."
                ),
                interface_getter=get_task_interface,
            ),
            TutorialStep(
                target_getter=get_log_button,
                message=self.tr(
                    "When you encounter issues while running, click this button and send the generated log zip file in the report folder to the developers."
                ),
                interface_getter=get_task_interface,
            ),
            TutorialStep(
                target_getter=get_monitor_main_area,
                message=self.tr(
                    "This is the Monitor page. It displays live footage once tasks are running."
                ),
                interface_getter=get_monitor_interface,
            ),
            TutorialStep(
                target_getter=get_schedule_main_area,
                message=self.tr(
                    "This is the Schedule page. Create timed triggers to run configurations automatically."
                ),
                interface_getter=get_schedule_interface,
            ),
        ]

    def _start_tutorial_sequence(self, force: bool = False):
        if not force and cfg.get(cfg.special_task_tutorial_shown):
            return
        if self._tutorial_overlay:
            if not force:
                return
            self._dismiss_tutorial_overlay()
        if getattr(self, "TaskInterface", None) is None:
            return
        start_delay_ms = 0
        if force:
            task_interface = getattr(self, "TaskInterface", None)
            if (
                task_interface is not None
                and self.stackedWidget.currentWidget() is not task_interface
            ):
                self.routes.open(task_interface)
                start_delay_ms = self._TUTORIAL_PAGE_SWITCH_DELAY_MS
        self._tutorial_pending = False
        self._tutorial_steps = self._build_tutorial_steps()
        self._tutorial_index = 0
        self._tutorial_any_step_shown = False
        QTimer.singleShot(start_delay_ms, self._show_next_tutorial_step)

    def _dismiss_tutorial_overlay(self) -> None:
        overlay = getattr(self, "_tutorial_overlay", None)
        if overlay is None:
            return
        try:
            overlay.closed.disconnect(self._on_tutorial_overlay_closed)
        except (TypeError, RuntimeError):
            pass
        overlay.close()
        self._tutorial_overlay = None

    def _replay_tutorial_sequence(self) -> None:
        """开发调试：忽略已完成标记，重新播放引导教程。"""
        self._dismiss_tutorial_overlay()
        self._start_tutorial_sequence(force=True)

    def _show_next_tutorial_step(self):
        if self._tutorial_index >= len(self._tutorial_steps):
            self._complete_tutorial_sequence()
            return

        step = self._tutorial_steps[self._tutorial_index]
        delay_ms = 0
        if step.interface_getter is not None:
            interface = step.interface_getter()
            if interface is not None:
                if self.stackedWidget.currentWidget() is not interface:
                    self.routes.open(interface)
                    delay_ms = self._TUTORIAL_PAGE_SWITCH_DELAY_MS

        QTimer.singleShot(delay_ms, self._present_current_tutorial_step)

    def _present_current_tutorial_step(self):
        if self._tutorial_index >= len(self._tutorial_steps):
            self._complete_tutorial_sequence()
            return

        step = self._tutorial_steps[self._tutorial_index]
        target = step.target_getter()
        if not target or not target.isVisible():
            logger.warning(
                "教程步骤目标不可用，已跳过: index=%s message=%s",
                self._tutorial_index,
                step.message,
            )
            self._tutorial_index += 1
            self._show_next_tutorial_step()
            return

        overlay = TutorialHighlightOverlay(self, target)
        overlay.set_message(step.message)
        overlay.closed.connect(self._on_tutorial_overlay_closed)
        overlay.show()
        self._tutorial_overlay = overlay
        self._tutorial_any_step_shown = True
        logger.info("展示教程步骤: %s", step.message)

    def _on_tutorial_overlay_closed(self):
        self._tutorial_overlay = None
        self._tutorial_index += 1
        self._show_next_tutorial_step()

    def _complete_tutorial_sequence(self):
        if cfg.get(cfg.special_task_tutorial_shown):
            return
        if not self._tutorial_any_step_shown:
            logger.warning("教程步骤均未成功展示，暂不标记为已完成")
            return
        task_interface = getattr(self, "TaskInterface", None)
        if task_interface is not None:
            self.routes.open(task_interface)
        cfg.set(cfg.special_task_tutorial_shown, True)
        logger.info("所有教程步骤已完成，配置已记录")

    def _on_announcement_closed(self):
        QTimer.singleShot(0, self._begin_tutorial_after_announcement)

    def _bootstrap_auto_update_and_run(self) -> None:
        """启动自动更新并串行等待，更新后再执行自动任务。"""
        self._pending_auto_run = bool(
            self._cli_auto_run or cfg.get(cfg.run_after_startup)
        )
        from app.utils.version_policy import is_auto_update_permitted

        auto_update_allowed = is_auto_update_permitted(
            config_enabled=bool(cfg.get(cfg.auto_update)),
            interface=self.service_coordinator.tasks.interface,
        )
        if auto_update_allowed:
            logger.info("自动更新已开启，准备启动自动更新线程")
            self._start_auto_update_thread()
            return
        if cfg.get(cfg.auto_update):
            logger.info(
                "配置已开启自动更新，但当前资源版本为 CI/Alpha，跳过自动更新"
            )
        # 未开启 UI 自动更新时，直接进入下一步：检查是否需要执行 bundle 自动更新
        logger.info("自动更新未开启，改为检查并执行 bundle 自动更新")
        self._check_and_start_bundle_update()

    def _start_auto_update_thread(self) -> None:
        """启动自动更新，复用设置页的更新器并避免重复。"""
        logger.info(
            "进入 _start_auto_update_thread，in_progress=%s",
            self._auto_update_in_progress,
        )
        if self._auto_update_in_progress:
            logger.info("自动更新已在进行，跳过启动")
            return

        setting_interface = getattr(self, "SettingInterface", None)
        if not self.service_coordinator or setting_interface is None:
            logger.warning(
                "自动更新未启动：更新器未就绪，改为检查并执行 bundle 自动更新"
            )
            # UI 自动更新无法启动时，直接进入 bundle 自动更新阶段
            self._check_and_start_bundle_update()
            return

        started = False
        self._auto_update_in_progress = True
        try:
            started = setting_interface.start_auto_update()
        except Exception as exc:
            logger.error("自动更新启动失败: %s", exc)
            started = False

        if started:
            self._auto_update_thread = getattr(setting_interface, "_updater", None)
            logger.info("自动更新线程已启动，线程对象=%s", self._auto_update_thread)
            return

        self._auto_update_in_progress = False
        self._auto_update_thread = None
        # UI 自动更新未成功启动，继续检查 bundle 自动更新
        logger.info("自动更新未成功启动，改为检查并执行 bundle 自动更新")
        self._check_and_start_bundle_update()

    def _schedule_auto_run(self) -> None:
        """Schedule startup auto-run after the update pipeline finishes."""
        if self._auto_run_scheduled:
            return
        should_run = self._cli_auto_run or cfg.get(cfg.run_after_startup)
        if not should_run:
            return
        self._auto_run_scheduled = True
        self.routes.on_task_start()

        submitter = self._startup_command_submitter
        if submitter is not None:
            try:
                response = submitter(self._cli_run_config_id)
                if getattr(response, "succeeded", True) is False:
                    logger.warning(
                        "Startup run request rejected: status=%s code=%s",
                        getattr(getattr(response, "status", None), "value", None),
                        getattr(response, "code", ""),
                    )
            except Exception as exc:
                logger.exception("Failed to submit startup run command", exc_info=exc)
            return

        async def _start_flow():
            try:
                target_id = self._cli_run_config_id
                if target_id:
                    started = await self.service_coordinator.run_configuration(
                        target_id
                    )
                    if not started:
                        logger.warning("Startup configuration could not be run: %s", target_id)
                    return
                await self.service_coordinator.runtime.run()
            except Exception as exc:
                logger.error("Startup auto-run failed: %s", exc)

        QTimer.singleShot(0, lambda: asyncio.create_task(_start_flow()))

    def _on_check_auto_run_after_update_cancel(self) -> None:
        """当更新被取消后，按统一流水线继续后续任务（bundle 更新 → 自动运行）。"""
        logger.info(
            "收到更新取消信号，auto_update_in_progress=%s, bundle_update_in_progress=%s, pending_auto_run=%s",
            self._auto_update_in_progress,
            self._bundle_update_in_progress,
            self._pending_auto_run,
        )
        # 如果配置/CLI 不需要启动后自动运行，则仅保证更新状态收尾即可
        should_run = self._cli_auto_run or cfg.get(cfg.run_after_startup)
        if not should_run:
            logger.info("未开启启动后自动运行，取消更新后不再调度后续任务")
            return

        # 标记后续需要自动运行，让统一更新流水线在合适时机调度
        self._pending_auto_run = True

        # 如果当前没有任何 UI/bundle 更新在进行，则可以直接调度自动运行
        if not self._auto_update_in_progress and not self._bundle_update_in_progress:
            logger.info("当前无进行中的更新任务，取消后直接调度自动运行")
            self._schedule_auto_run()
            self._pending_auto_run = False

    def _on_update_stopped_main(self, status: int):
        """监听更新结束，串行触发自动运行或提示重启。"""
        logger.info(
            "收到更新结束信号，status=%s，pending_auto_run=%s，setting_update_completed=%s，bundle_update_in_progress=%s",
            status,
            self._pending_auto_run,
            self._setting_update_completed,
            self._bundle_update_in_progress,
        )

        # 判断是设置更新还是 bundle 更新
        if self._auto_update_in_progress and not self._bundle_update_in_progress:
            # 这是设置更新完成
            logger.info("设置更新完成，status=%s", status)
            self._setting_update_completed = True
            self._auto_update_in_progress = False
            self._auto_update_thread = None

            if status == 1:
                # 热更新完成后，重新设置窗口标题（延迟到下一个事件循环，确保 reinit 完成）
                QTimer.singleShot(0, self.set_title)
                # 检查是否需要启动 bundle 更新
                self._check_and_start_bundle_update()
                return
            elif status == 2:
                # 需要重启完成更新，触发立即更新提示
                self._auto_update_pending_restart = True
                self._pending_auto_run = False
                setting_interface = getattr(self, "SettingInterface", None)
                logger.info(
                    "设置更新需要重启完成更新，auto_update=%s，设置页存在=%s",
                    cfg.get(cfg.auto_update),
                    bool(setting_interface),
                )
                if setting_interface:
                    setting_interface.trigger_instant_update_prompt(
                        auto_accept=setting_interface._is_auto_update_enabled()
                    )
                else:
                    logger.warning("SettingInterface 不存在，无法触发立即更新提示")
                return

            # 其他 status，检查是否需要启动 bundle 更新
            self._check_and_start_bundle_update()
            return

        if self._bundle_update_in_progress:
            # 这是 bundle 更新完成（单个bundle）
            logger.info("Bundle 更新完成（单个），status=%s", status)
            # 注意：所有bundle更新完成信号由 bundle_interface 的 _start_next_update 发送
            # 这里不需要发送 all_updates_completed 信号
            return

        # 其他情况（可能是手动触发的更新）
        self._auto_update_in_progress = False
        self._auto_update_thread = None
        if status == 1:
            # 热更新完成后，重新设置窗口标题（延迟到下一个事件循环，确保 reinit 完成）
            QTimer.singleShot(0, self.set_title)
            if self._pending_auto_run:
                self._schedule_auto_run()
            self._pending_auto_run = False
            return
        if status == 2:
            self._auto_update_pending_restart = True
            self._pending_auto_run = False
            setting_interface = getattr(self, "SettingInterface", None)
            logger.info(
                "检测到需要重启完成更新，auto_update=%s，设置页存在=%s",
                cfg.get(cfg.auto_update),
                bool(setting_interface),
            )
            if setting_interface:
                setting_interface.trigger_instant_update_prompt(
                    auto_accept=setting_interface._is_auto_update_enabled()
                )
            else:
                logger.warning("SettingInterface 不存在，无法触发立即更新提示")
            return
        if self._pending_auto_run:
            self._schedule_auto_run()
        self._pending_auto_run = False

    def _check_and_start_bundle_update(self):
        """检查并启动 bundle 更新"""
        from app.utils.version_policy import is_auto_update_permitted

        bundle_auto_update_enabled = is_auto_update_permitted(
            config_enabled=bool(cfg.get(cfg.bundle_auto_update)),
            interface=self.service_coordinator.tasks.interface,
        )
        if cfg.get(cfg.bundle_auto_update) and not bundle_auto_update_enabled:
            logger.info(
                "Bundle 自动更新已配置开启，但当前资源版本为 CI/Alpha，跳过自动更新"
            )

        if not bundle_auto_update_enabled:
            logger.info("Bundle 自动更新未开启，直接发送所有更新完成信号")
            signalBus.all_updates_completed.emit()
            # 处理自动运行
            if self._pending_auto_run:
                self._schedule_auto_run()
            self._pending_auto_run = False
            return

        # 检查是否有 bundle 需要更新
        bundle_interface = getattr(self, "BundleInterface", None)
        if not bundle_interface:
            logger.warning("BundleInterface 不存在，无法启动 bundle 更新")
            signalBus.all_updates_completed.emit()
            if self._pending_auto_run:
                self._schedule_auto_run()
            self._pending_auto_run = False
            return

        # 启动 bundle 自动更新
        logger.info("Bundle 自动更新已开启，开始更新所有 bundle")
        self._bundle_update_in_progress = True
        try:
            bundle_interface.start_auto_update_all()
        except Exception as e:
            logger.error(f"启动 bundle 自动更新失败: {e}", exc_info=True)
            self._bundle_update_in_progress = False
            signalBus.all_updates_completed.emit()
            if self._pending_auto_run:
                self._schedule_auto_run()
            self._pending_auto_run = False

    def _on_all_updates_completed(self):
        """所有更新完成回调"""
        logger.info("收到所有更新完成信号")
        # 所有更新（UI + bundle）完成后，如果还有待执行的自动运行，则在此统一调度
        if self._pending_auto_run:
            logger.info("所有更新已完成，开始执行启动后自动运行任务")
            self._schedule_auto_run()
            self._pending_auto_run = False

    def _apply_auto_minimize_on_startup(self) -> None:
        """在启动完成后根据配置自动最小化窗口。"""
        if not cfg.get(cfg.auto_minimize_on_startup):
            return
        QTimer.singleShot(0, self.showMinimized)

    def _on_announcement_button_clicked(self, auto_show: bool = False):
        """处理公告按钮点击，弹出公告对话框或提示无内容。

        Args:
            auto_show: 如果为 True，表示是通过方法自动唤醒的（第一次打开或公告更新），
                      将使用带延迟关闭功能的对话框；如果为 False，表示用户手动点击，
                      使用普通对话框。
        """
        # 如果公告功能被禁用，直接返回
        if not getattr(self, "_announcement_enabled", True):
            return
        if auto_show and not self._is_welcome_announcement_auto_show_permitted():
            logger.info("CI 资源版本，跳过 welcome 公告自动弹窗")
            QTimer.singleShot(0, self._maybe_start_tutorial_for_no_announcement)
            return

        self._refresh_announcement_sections()

        if not self._announcement_content:
            self.show_info_bar("info", self._announcement_empty_hint)
            return

        # 检查当前记录的公告与当前运行的“总公告内容”是否一致
        announcement_mismatch = self._is_announcement_mismatch()

        # 根据公告内容是否一致决定使用哪个对话框类
        if announcement_mismatch:
            # 公告内容不一致，使用带延迟关闭功能的对话框
            dialog = DelayedCloseNoticeMessageBox(
                parent=self,
                title=self._announcement_title,
                content=self._announcement_content,
                enable_delay=True,
            )
        else:
            # 公告内容一致，使用普通对话框（无延迟）
            dialog = NoticeMessageBox(
                parent=self,
                title=self._announcement_title,
                content=self._announcement_content,
            )

        dialog.button_yes.hide()
        dialog.button_cancel.setText(self.tr("Close"))
        result = dialog.exec()

        # 只有在公告内容不一致且用户关闭对话框时，才更新配置
        # 这样如果用户不关闭对话框，下次启动时还会弹出
        if announcement_mismatch and self._announcement_content:
            # 用户关闭了对话框，更新配置，下次不会再弹出
            payload = {
                "v": 3,
                "sig": self._get_current_announcement_signature(),
                # 不保存 welcome 原文，只保存 md5 用于判断是否变更
                "welcome_md5": getattr(self, "_current_welcome_md5", "") or "",
            }
            cfg.set(cfg.announcement, json.dumps(payload, ensure_ascii=False))
            logger.info("用户关闭公告对话框，已更新公告配置（总公告签名）")
        self._on_announcement_closed()

    def set_announcement_content(self, title: Optional[str], content) -> None:
        """更新公告数据，外部可以通过调用该方法传入内容。"""
        self._announcement_title = title or self.tr("Announcement")
        self._announcement_content = self._normalize_announcement_content(content)

    def _normalize_announcement_content(self, content) -> Dict[str, str]:
        """将各种形式的公告内容规整为路由标题字典。"""
        if not content:
            return {}
        if isinstance(content, dict):
            return {
                str(key): str(value)
                for key, value in content.items()
                if value is not None
            }

        if isinstance(content, (list, tuple, set)):
            normalized = {}
            for index, entry in enumerate(content, start=1):
                label = self.tr("Item ") + str(index)
                normalized[label] = str(entry)
            return normalized

        return {self.tr("Detail"): str(content)}

    def show_info_bar(self, level: str, message: str, position: int | None = None):
        """根据等级显示 InfoBar 提示。"""
        level_name = (level or "").lower()
        show_method = {
            "info": InfoBar.info,
            "warning": InfoBar.warning,
            "error": InfoBar.error,
        }.get(level_name, InfoBar.info)
        level_title = {
            "info": self.tr("Info"),
            "warning": self.tr("Warning"),
            "error": self.tr("Error"),
        }.get(level_name, self.tr("Info"))

        if position is None:
            position = InfoBarPosition.TOP_RIGHT.value

        show_method(
            title=level_title,
            content=message,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition(position),
            duration=(
                -1
                if level_name == "error"
                else self._calculate_info_bar_duration(message)
            ),
            parent=self,
        )
        logger.info(f" 显示 InfoBar 提示：{message}")

    def _calculate_info_bar_duration(self, message: str) -> int:
        """根据消息长度计算 InfoBar 显示时长，最少 1.5s。"""
        if not message:
            return 1500
        duration = len(message) * 150
        return max(1500, duration)

    def _on_focus_toast(self, message: str):
        """处理 focus toast 渠道：应用内轻提示，短暂浮现后自动消失"""
        InfoBar.info(
            title="",
            content=message,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=self._calculate_info_bar_duration(message),
            parent=self,
        )

    def _on_focus_notification(self, message: str):
        """处理 focus notification 渠道：推送到 OS 通知中心"""
        if not self.tray.notify(message):
            self._on_focus_toast(message)

    def _on_focus_dialog(self, message: str):
        """处理 focus dialog 渠道：非阻塞式对话框，任务在后台继续执行"""
        from qfluentwidgets import MessageBox

        dialog = MessageBox(self.tr("Info"), message, self)
        dialog.cancelButton.hide()
        dialog.show()

    def _on_focus_modal(self, message: str):
        """Show a modal window without entering a nested qasync event loop."""
        from qfluentwidgets import MessageBox

        dialog = MessageBox(self.tr("Confirm"), message, self)
        dialog.cancelButton.hide()
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()

    def _on_resource_run_confirmation_requested(self, payload: dict):
        """首次运行资源包前弹窗确认名称 / 联系方式 / GitHub。"""
        from app.widget.resource_run_confirm_dialog import ResourceRunConfirmDialog

        info = payload if isinstance(payload, dict) else {}
        dialog = ResourceRunConfirmDialog(
            self,
            resource_name=str(info.get("name") or ""),
            contact=str(info.get("contact") or ""),
            github=str(info.get("github") or ""),
            github_owner=str(info.get("github_owner") or ""),
            github_repo=str(info.get("github_repo") or ""),
        )
        def finish(code):
            self.service_coordinator.runtime.submit_resource_run_confirmation(
                info, code == QDialog.DialogCode.Accepted
            )
            dialog.deleteLater()

        dialog.finished.connect(finish)
        dialog.open()
        # The dialog may be deleted before qasync dispatches the answer.
        def dismiss():
            from shiboken6 import isValid
            if isValid(dialog) and dialog.isVisible():
                dialog.reject()

        return dismiss

    def is_admin(self):
        """判断是否为管理员权限"""
        if not sys.platform.startswith("win32"):
            return False
        import ctypes

        try:
            return ctypes.windll.shell32.IsUserAnAdmin()
        except Exception as e:
            logger.error(f" 检查权限失败，错误信息：{e}")
            return False

    def set_title(self):
        """设置窗口标题"""
        default_name = self.tr("ChainFlow Assistant")
        base_title = self.service_coordinator.interface_api.resolve_display_title(
            default_name
        )

        if cfg.get(cfg.multi_resource_adaptation):
            from app.common.__version__ import __version__

            # 多资源模式下：显示应用名 + 应用版本 + 资源标题
            prefix = f"{self.tr('MFW-ChainFlow Assistant')} {__version__}"
            title = f"{prefix} {base_title}".strip()
            self.setWindowIcon(app_logo_icon())
        else:
            title = base_title

        # 刷新运行时标记：是否为管理员权限（供其他界面快速读取）
        try:
            admin = bool(self.is_admin())
            cfg.set(cfg.is_admin, admin)
        except Exception:
            admin = bool(self.is_admin())

        if admin:
            title += " " + self.tr("admin")
        logger.info(f" 设置窗口标题：{title}")
        self.setWindowTitle(title)

    def resizeEvent(self, e):
        """重写尺寸事件。"""
        super().resizeEvent(e)
        if hasattr(self, "splashScreen"):
            self.splashScreen.resize(self.size())
        if self.background:
            self.background.resize()
        if hasattr(self, "_tutorial_overlay") and self._tutorial_overlay:
            self._tutorial_overlay.resize(self.size())
        if self._shutdown_overlay:
            self._shutdown_overlay.setGeometry(self.rect())

    def _init_shutdown_overlay(self) -> None:
        """初始化关闭时的加载遮罩。"""
        self._shutdown_overlay = QWidget(self)
        self._shutdown_overlay.hide()
        self._shutdown_overlay.setGeometry(self.rect())
        self._shutdown_overlay.setStyleSheet("background-color: rgba(0, 0, 0, 110);")

        layout = QVBoxLayout(self._shutdown_overlay)
        layout.setContentsMargins(32, 32, 32, 32)
        layout.setSpacing(12)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._shutdown_indicator = IndeterminateProgressRing(self._shutdown_overlay)
        self._shutdown_indicator.setFixedSize(56, 56)
        layout.addWidget(
            self._shutdown_indicator, 0, Qt.AlignmentFlag.AlignHCenter
        )

        self._shutdown_label = BodyLabel(self.tr("Stopping task..."), self._shutdown_overlay)
        self._shutdown_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._shutdown_label.setStyleSheet(
            "color: white; font-size: 18px; font-weight: 600; background: transparent;"
        )
        layout.addWidget(self._shutdown_label)

        self._shutdown_sub_label = BodyLabel(
            self.tr("Please wait..."), self._shutdown_overlay
        )
        self._shutdown_sub_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._shutdown_sub_label.setStyleSheet(
            "color: rgba(255, 255, 255, 0.88); font-size: 13px; background: transparent;"
        )
        layout.addWidget(self._shutdown_sub_label)

    def _show_shutdown_overlay(self) -> None:
        if not self._shutdown_overlay or not self._shutdown_indicator:
            return
        was_visible = self._shutdown_overlay.isVisible()
        self._shutdown_overlay.setGeometry(self.rect())
        self._shutdown_overlay.raise_()
        self._shutdown_overlay.show()
        self._shutdown_indicator.start()
        if not was_visible:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)

    def _hide_shutdown_overlay(self) -> None:
        was_visible = bool(
            self._shutdown_overlay and self._shutdown_overlay.isVisible()
        )
        if self._shutdown_indicator:
            self._shutdown_indicator.stop()
        if self._shutdown_overlay:
            self._shutdown_overlay.hide()
        if was_visible:
            QApplication.restoreOverrideCursor()

    def _prepare_ui_shutdown(self) -> None:
        """先停用 UI 侧入口，避免后台清理期间又启动任务或留下托盘资源。"""
        if self._shutdown_ui_cleanup_completed:
            return
        self._shutdown_ui_cleanup_completed = True

        cleanup_steps: list[tuple[str, Callable[[], None]]] = [
            ("日志打包", self.archive_dialog.shutdown),
            ("托盘图标", self.tray.close),
            ("主题监听", self.appearance.close),
        ]
        hotkey_manager = getattr(self, "_hotkey_manager", None)
        if hotkey_manager is not None:
            cleanup_steps.insert(1, ("全局快捷键", hotkey_manager.shutdown))
        for step_name, cleanup in cleanup_steps:
            try:
                cleanup()
            except Exception:
                logger.exception("关闭阶段清理%s失败", step_name)

    def closeEvent(self, e):
        """关闭事件。资源清理完成前保持窗口存活，避免事件循环提前退出。"""
        if not (self._allow_window_close and self._shutdown_cleanup_completed):
            e.ignore()
            remember_geometry(self)
            self.routes.remember()
            self._prepare_ui_shutdown()
            self._show_shutdown_overlay()
            QTimer.singleShot(0, self.clear_thread_async)
            return

        self._hide_shutdown_overlay()
        e.accept()
        super().closeEvent(e)

    def _onThemeChangedFinished(self):
        """主题更改完成时的处理。"""
        super()._onThemeChangedFinished()

        if self.appearance:
            self.appearance.on_theme_changed()

    def clear_thread_async(self) -> None:
        """异步等待运行和监控退出，再清理桌面服务。"""
        if self._shutdown_cleanup_completed:
            self._allow_window_close = True
            QTimer.singleShot(0, self.close)
            return
        if self._shutdown_cleanup_started:
            return

        self._shutdown_cleanup_started = True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.exception("事件循环已停止，运行时由主入口收尾")
            self._start_shutdown_cleanup_thread()
            return
        self._shutdown_stop_task = loop.create_task(
            self._stop_all_runtimes_before_cleanup(),
            name="mfw-window-shutdown-stop-all",
        )

    async def _stop_all_runtimes_before_cleanup(self) -> None:
        """超时只报告等待中的配置，不能并发销毁仍在运行的原生对象。"""
        try:
            pending = await self.service_coordinator.close(timeout=5.0)
            if pending:
                logger.warning("仍在等待以下配置安全退出: %s", ", ".join(pending))
            await self.service_coordinator.close()
            await self.archives.close()
        except Exception:
            self._shutdown_cleanup_started = False
            logger.exception("关闭运行时失败")
            return
        finally:
            self._shutdown_stop_task = None
        self._start_shutdown_cleanup_thread()

    def _start_shutdown_cleanup_thread(self) -> None:
        """启动不会阻塞 Qt 主线程的同步资源清理线程。"""
        if self._shutdown_cleanup_completed or self._shutdown_cleanup_thread is not None:
            return
        cleanup_thread = threading.Thread(
            target=self._run_shutdown_cleanup,
            name="MainWindowShutdownCleanup",
            daemon=True,
        )
        self._shutdown_cleanup_thread = cleanup_thread
        try:
            cleanup_thread.start()
        except Exception:
            self._shutdown_cleanup_thread = None
            logger.exception("启动后台清理线程失败，改为同步清理")
            self._run_shutdown_cleanup()

    def _run_shutdown_cleanup(self) -> None:
        """执行可能阻塞的退出清理；每个步骤独立失败，避免阻断后续回收。"""
        cleanup_steps: tuple[tuple[str, Callable[[], None]], ...] = (
            (
                "通知线程",
                self.service_coordinator.runtime.stop_notification_thread,
            ),
            ("更新线程", self._stop_update_workers),
        )
        try:
            for step_name, cleanup in cleanup_steps:
                try:
                    cleanup()
                except Exception:
                    logger.exception("关闭阶段清理%s失败", step_name)
        finally:
            self._invoke_in_ui(self._finish_shutdown_cleanup)

    def _finish_shutdown_cleanup(self) -> None:
        """回到 UI 线程提交最终关闭。"""
        if self._shutdown_cleanup_completed:
            return
        self._shutdown_cleanup_completed = True
        self._shutdown_cleanup_thread = None
        self._allow_window_close = True
        self.close()

    def _stop_update_workers(self):
        """停止更新相关线程/进程，避免退出时残留。"""
        setting_interface = getattr(self, "SettingInterface", None)
        if not setting_interface:
            return

        updater = getattr(setting_interface, "_updater", None)
        if updater and updater.isRunning():
            try:
                if hasattr(updater, "stop"):
                    updater.stop()
                if not updater.wait(5000):
                    updater.terminate()
                logger.debug("关闭资源更新线程")
            except Exception as e:
                logger.exception("关闭资源更新线程失败", exc_info=e)

        checker = getattr(setting_interface, "_update_checker", None)
        if checker and checker.isRunning():
            try:
                checker.requestInterruption()
                checker.quit()
                if not checker.wait(3000):
                    checker.terminate()
                logger.debug("关闭更新检查线程")
            except Exception as e:
                logger.exception("关闭更新检查线程失败", exc_info=e)

        legacy_updater = getattr(setting_interface, "Updatethread", None)
        if legacy_updater:
            try:
                legacy_updater.quit()
                if hasattr(legacy_updater, "wait") and not legacy_updater.wait(5000):
                    legacy_updater.terminate()
                logger.debug("关闭更新线程")
            except Exception as e:
                logger.exception("关闭更新线程失败", exc_info=e)

        legacy_self = getattr(setting_interface, "update_self", None)
        if legacy_self:
            try:
                quit_fn = getattr(legacy_self, "quit", None)
                if callable(quit_fn):
                    quit_fn()
                term_fn = getattr(legacy_self, "terminate", None)
                wait_fn = getattr(legacy_self, "wait", None)
                if callable(wait_fn) and not wait_fn(5000) and callable(term_fn):
                    term_fn()
                elif callable(term_fn) and not callable(wait_fn):
                    term_fn()
                logger.debug("关闭更新自身进程")
            except Exception as e:
                logger.exception("关闭更新自身进程失败", exc_info=e)
