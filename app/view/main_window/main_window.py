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
import json
import sys
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import (
    QEvent,
    QSize,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
)
from PySide6.QtWidgets import (
    QWidget,
)
from qfluentwidgets import (
    MSFluentWindow,
    SplashScreen,
)

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.desktop.archive_service import ArchiveService
from app.desktop.contracts import UpdateKind, UpdateOutcome, UpdateSource
from app.desktop.coordinator import ServiceCoordinator
from app.utils.asset_paths import (
    DEFAULT_APP_LOGO_FILE,
    app_logo_icon,
    resolve_window_icon,
)
from app.utils.hotkey_manager import GlobalHotkeyManager
from app.utils.local_update import path_is_update_archive_readable
from app.utils.logger import logger
from app.view.main_window.announcements import Announcements
from app.view.main_window.appearance import WindowBackground, WindowTheme
from app.view.main_window.archive import ArchiveDialogController
from app.view.main_window.exit_flow import WindowExit
from app.view.main_window.geometry import (
    adjust_macos_title_bar,
    remember_geometry,
    restore_geometry,
)
from app.view.main_window.navigation import WindowNavigation
from app.view.main_window.pages import DesktopPages
from app.view.main_window.prompts import WindowPrompts
from app.view.main_window.tray import WindowTray
from app.view.main_window.tutorial import Tutorial


class MainWindow(MSFluentWindow):

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop | None = None,
        auto_run: bool = False,
        startup_config_id: str | None = None,
        force_enable_test: bool = False,
        startup_command_submitter: Callable[[str | None], Any] | None = None,
        stop_commands: Callable[[], None] | None = None,
    ):
        # 在 super().__init__() 之前初始化可能被 resizeEvent 访问的属性，避免属性不存在错误
        self.background = None
        self.tray = None
        self.appearance = None
        self.exit_flow = None
        super().__init__()
        self._loop = loop
        self._cli_auto_run = bool(auto_run)
        # 只要 CLI 显式指定了配置，就把后续自动运行绑定到该 ID。自动更新可能
        # 延迟 direct-run；无效 ID 也应拒绝启动，不能回退运行原配置。
        self._cli_run_config_id = (startup_config_id or "").strip() or None
        self._startup_command_submitter = startup_command_submitter
        self._auto_run_scheduled = False  # 标记是否已调度过启动后自动运行，避免重复触发
        cfg.set(cfg.save_screenshot, False)
        # 高级启动选项（截图/输入方式等）由用户配置持久化，重启后保持生效

        self.appearance = WindowTheme(self)
        self.tray = WindowTray(self)
        self.routes = WindowNavigation(self, super().switchTo)

        # 初始化配置管理器
        multi_config_path = Path.cwd() / "config" / "multi_config.json"
        self.service_coordinator = ServiceCoordinator(multi_config_path)

        self.prompts = WindowPrompts(
            self, self.service_coordinator.runtime, self.service_coordinator.view_signals, self.tray
        )
        self.announcements = Announcements(self, self.service_coordinator.interface_api)
        self.tutorial = Tutorial(
            self, self.routes, self.service_coordinator.runtime, self.service_coordinator.view_signals
        )
        self.announcements.ready.connect(self.tutorial.start)
        self.archives = ArchiveService(Path.cwd(), self)


        # 初始化窗口
        self.initWindow()
        self.pages = DesktopPages(
            self, self.service_coordinator, direct_run=self._cli_auto_run,
            developer=force_enable_test,
        )
        self.archive_dialog = ArchiveDialogController(
            self, self.archives, self.service_coordinator.interface_api,
            self.pages.tasks.snapshot_log_images,
        )

        # 添加导航项
        self.splashScreen.finish()
        self.announcements.schedule()

        # 连接公共信号
        self.connectSignalToSlot()

        # 检查是否有待显示的错误信息（配置加载错误等）
        self.prompts.show_pending(self.service_coordinator.get_pending_error_message())
        self._check_updater_error_file()
        try:
            event_loop = self._loop or asyncio.get_event_loop()
        except RuntimeError:
            event_loop = None
        self._hotkey_manager = GlobalHotkeyManager(event_loop)
        self.exit_flow = WindowExit(
            self, self.service_coordinator, self.pages.monitor.controls, self.archives,
            self.service_coordinator.updates,
            (
                stop_commands or (lambda: None), self._hotkey_manager.shutdown,
                self.routes.remember, self._remember_geometry, self.prompts.shutdown,
                self.announcements.shutdown, self.tutorial.shutdown,
                self.archive_dialog.shutdown, self.tray.close, self.appearance.close,
            ),
        )
        self._hotkey_manager.setup(
            start_factory=self.pages.tasks.run_controls.start,
            stop_factory=self.pages.tasks.run_controls.stop,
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
                self.pages.settings.run_multi_resource_post_enable_tasks()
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
        if self.exit_flow and self.exit_flow.started:
            return
        package = self._dropped_update_archive_path(event)
        if package is None:
            super().dropEvent(event)
            return
        event.acceptProposedAction()
        setting_interface = self.pages.settings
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
        self.service_coordinator.updates.batch_finished.connect(self._on_update_batch)
        signalBus.desktop_exit_requested.connect(self.request_exit, Qt.ConnectionType.QueuedConnection)
        signalBus.multi_resource_adaptation_enabled.connect(
            self._on_multi_resource_adaptation_enabled
        )

    def _on_multi_resource_adaptation_enabled(self):
        self.announcements.disable()
        self.pages.enable_bundles()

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
            setting_interface = self.pages.settings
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
        if self.exit_flow and not self.exit_flow.started:
            self._hotkey_manager.reload()

    def _bootstrap_auto_update_and_run(self) -> None:
        """启动自动更新并串行等待，更新后再执行自动任务。"""
        if self.exit_flow and self.exit_flow.started:
            return
        from app.utils.version_policy import is_auto_update_permitted
        if is_auto_update_permitted(
            config_enabled=bool(cfg.get(cfg.auto_update)),
            interface=self.service_coordinator.tasks.interface,
        ) and self.pages.settings.start_auto_update():
            return
        self._check_and_start_bundle_update()

    def _schedule_auto_run(self) -> None:
        """Schedule startup auto-run after the update pipeline finishes."""
        if self.exit_flow and self.exit_flow.started:
            return
        if self.service_coordinator.updates.unavailable:
            logger.warning("更新未完整恢复，跳过自动运行")
            return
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

    def _on_update_batch(self, batch):
        if self.exit_flow.started or batch.source == UpdateSource.CHECK:
            return
        if batch.kind == UpdateKind.BUNDLE:
            if batch.source == UpdateSource.STARTUP:
                self._schedule_auto_run()
            return
        for result in batch.results:
            if result.outcome == UpdateOutcome.RESTART:
                accepted = self.pages.settings.trigger_instant_update_prompt(
                    auto_accept=batch.source == UpdateSource.STARTUP
                )
                if accepted:
                    self.service_coordinator.updates.begin_shutdown()
                    return
                self.service_coordinator.updates.resolve_restart(result.target.operation_id)
        if batch.source == UpdateSource.STARTUP:
            self._check_and_start_bundle_update()

    def _check_and_start_bundle_update(self):
        if self.exit_flow.started:
            return
        from app.utils.version_policy import is_auto_update_permitted
        if is_auto_update_permitted(
            config_enabled=bool(cfg.get(cfg.bundle_auto_update)),
            interface=self.service_coordinator.tasks.interface,
        ) and self.pages.bundles.start_auto_update_all():
            return
        self._schedule_auto_run()

    def _apply_auto_minimize_on_startup(self) -> None:
        """在启动完成后根据配置自动最小化窗口。"""
        if not cfg.get(cfg.auto_minimize_on_startup):
            return
        QTimer.singleShot(0, self.showMinimized)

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
        if self.exit_flow:
            self.exit_flow.overlay.setGeometry(self.rect())

    def _remember_geometry(self):
        remember_geometry(self)

    def prepare_exit(self):
        self.exit_flow.prepare()

    def request_exit(self):
        """IPC, post-action and installer exit without an interactive draft prompt."""
        self.exit_flow.request()

    async def finish_shutdown(self):
        await self.exit_flow.finish()

    def closeEvent(self, event):
        if self.exit_flow is None or not self.exit_flow.completed:
            event.ignore()
            if self.exit_flow:
                self.exit_flow.user_close()
            return
        self.exit_flow.overlay.end()
        event.accept()
        super().closeEvent(event)

    def _onThemeChangedFinished(self):
        super()._onThemeChangedFinished()
        if self.appearance:
            self.appearance.on_theme_changed()
