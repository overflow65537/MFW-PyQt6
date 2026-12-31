import re
from collections.abc import Callable
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import (
    QCoreApplication,
    QEasingCurve,
    QPropertyAnimation,
    QSize,
    Qt,
    QUrl,
)
from PySide6.QtGui import QDesktopServices, QFontMetrics, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QProgressBar,
    QSizePolicy,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import BodyLabel, ScrollArea, TransparentPushButton
from qfluentwidgets import FluentIcon as FIF

from app.common import __version__ as version_meta
from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.desktop.contracts import UpdateKind, UpdateOutcome, UpdateSource
from app.presentation.updates import UpdateViewModel
from app.utils.asset_paths import DEFAULT_APP_LOGO_FILE, load_app_logo_pixmap
from app.utils.logger import logger
from app.utils.maafw_version import framework_version_text
from app.utils.markdown_helper import render_markdown
from app.utils.release_notes import load_release_notes, resolve_project_name
from app.utils.rich_text_helper import apply_rich_text_html, configure_rich_text_label
from app.widget.marquee_label import OptionLabel
from app.widget.notice_message import NoticeMessageBox

_CONTACT_URL_PATTERN = re.compile(r"(?:https?://|www\.)[^\s，,]+")
# 检测已经是 Markdown 链接格式的文本： [text](url)
_MARKDOWN_LINK_PATTERN = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
# 已是 HTML 超链接（避免误处理 href 内的 URL）
_HTML_ANCHOR_PATTERN = re.compile(r"<a\s+[^>]*href\s*=", re.IGNORECASE)
UI_VERSION = getattr(version_meta, "__version__", "v0.0.1")


class UpdateHeader(QFrame):
    _DETAIL_BUTTON_STYLE = """
        TransparentPushButton {
            color: rgba(255, 255, 255, 0.85);
            border: 1px solid rgba(255, 255, 255, 0.3);
            border-radius: 12px;
            padding: 6px 14px;
            background-color: rgba(255, 255, 255, 0.04);
            text-align: left;
        }
        TransparentPushButton:hover {
            background-color: rgba(255, 255, 255, 0.08);
        }
    """

    def __init__(self, service_coordinator, parent=None):
        super().__init__(parent)
        self._service_coordinator = service_coordinator

        self.updates = service_coordinator.updates
        self.update_model = UpdateViewModel(self.updates, self)
        self._shown_operation = None
        self._last_progress_time: float | None = None
        self._last_downloaded_bytes = 0
        self._progress_content_animation: QPropertyAnimation | None = None
        self._build_update_header()
        self._refresh_update_header()
        service_coordinator.view_signals.config_changed.connect(
            self._refresh_update_header
        )
        service_coordinator.view_signals.resources_enabled.connect(
            self._refresh_update_header
        )
        self.update_model.changed.connect(self._render_updates)
        self.updates.completed.connect(self._update_completed)
        self._render_updates()

    def _apply_markdown_to_label(self, label: BodyLabel, content: str | None) -> None:
        """把 Markdown 文本渲染到标签并开启链接交互。"""
        apply_rich_text_html(label, render_markdown(content))

    def _linkify_contact_urls(self, contact: str) -> str:
        """
        把联系方式中的网址转换成 Markdown 超链接。

        如果文本中已经包含 Markdown 链接格式（如 [text](url)）或 HTML <a href>，
        则不再处理，避免破坏 href 属性内的 URL。
        """
        if not contact:
            return contact

        stripped = contact.strip()
        if stripped.startswith("<") or _HTML_ANCHOR_PATTERN.search(contact):
            return contact

        # 如果文本中已经包含 Markdown 链接格式，直接返回（避免重复处理）
        if _MARKDOWN_LINK_PATTERN.search(contact):
            return contact

        # 否则，对裸 URL 进行自动转换
        def replace(match: re.Match[str]) -> str:
            url = match.group(0)
            href = url if url.startswith(("http://", "https://")) else f"http://{url}"
            return f"[{url}]({href})"

        return _CONTACT_URL_PATTERN.sub(replace, contact)

    def _build_update_header(self):
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setObjectName("updateHeaderCard")
        self.setStyleSheet("border-radius: 12px;")
        self.setMinimumHeight(220)

        header_layout = QVBoxLayout(self)
        header_layout.setContentsMargins(20, 20, 20, 20)
        header_layout.setSpacing(16)

        top_row = QHBoxLayout()
        top_row.setSpacing(16)

        self.icon_label = BodyLabel(self)
        self.icon_label.setFixedSize(72, 72)
        self._apply_header_icon(DEFAULT_APP_LOGO_FILE)
        # 图标整体在该行内顶部对齐
        top_row.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignTop)

        info_column = QVBoxLayout()
        info_column.setSpacing(6)

        title_text = QCoreApplication.translate(
            "SettingInterface", "ChainFlow Assistant"
        )
        self.resource_name_label = OptionLabel(title_text, self)
        self.resource_name_label.setStyleSheet("font-size: 24px; font-weight: 600;")
        self.resource_name_label.ensurePolished()
        _title_fm = QFontMetrics(self.resource_name_label.font())
        self.resource_name_label.setFixedHeight(
            min(56, max(30, _title_fm.ascent() + _title_fm.descent() + 6))
        )
        self.resource_name_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.resource_name_label.setWordWrap(False)
        self.resource_name_label.setMarqueeConfig(
            speed_px_per_sec=28.0, interval_ms=30, pause_ms=1200
        )
        self.resource_name_label.setToolTip(title_text)
        self.contact_label = BodyLabel("", self)
        self.contact_label.setStyleSheet("color: rgba(255, 255, 255, 0.7);")
        self.contact_label.setWordWrap(True)
        info_column.addWidget(self.resource_name_label)
        info_column.addWidget(self.contact_label)
        top_row.addLayout(info_column, 1)
        header_layout.addLayout(top_row)

        # 版本信息统一放到一行里展示：当前版本 / 最新版本 / UI版本 / MaaFW版本
        self.version_label = BodyLabel("", self)
        self.version_label.setStyleSheet("color: rgba(255, 255, 255, 0.7);")

        version_layout = QHBoxLayout()
        version_layout.setSpacing(12)
        version_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        version_column = QVBoxLayout()
        version_column.setSpacing(4)
        version_column.addWidget(self.version_label)
        version_layout.addLayout(version_column)
        version_layout.addStretch(1)
        header_layout.addLayout(version_layout)

        detail_row = QHBoxLayout()
        detail_row.setSpacing(12)
        detail_row.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )

        self.license_button = self._create_detail_button(
            QCoreApplication.translate("SettingInterface", "License"), FIF.CERTIFICATE
        )
        self.github_button = self._create_detail_button(
            QCoreApplication.translate("SettingInterface", "GitHub URL"), FIF.GITHUB
        )
        self.update_button = self._create_detail_button(
            QCoreApplication.translate("SettingInterface", "Update"), FIF.UPDATE
        )
        self.update_log_button = self._create_detail_button(
            QCoreApplication.translate("SettingInterface", "Open update log"),
            FIF.QUICK_NOTE,
        )

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.progress_bar.setVisible(True)
        self.progress_info_label = BodyLabel("", self)
        self.progress_info_label.setStyleSheet("color: rgba(255, 255, 255, 0.7);")
        self.progress_info_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.progress_info_label.setSizePolicy(
            QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed
        )
        self.progress_info_label.setVisible(True)
        self.progress_container = QWidget(self)
        self.progress_container.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.progress_stack = QStackedLayout(self.progress_container)
        self.progress_stack.setContentsMargins(0, 0, 0, 0)
        self.progress_content_widget = QWidget()
        self.progress_content_layout = QHBoxLayout(self.progress_content_widget)
        self.progress_content_layout.setContentsMargins(0, 0, 0, 0)
        self.progress_content_layout.setSpacing(8)
        self.progress_content_layout.addWidget(self.progress_bar, 1)
        self.progress_content_layout.addWidget(self.progress_info_label)
        self.progress_content_effect = QGraphicsOpacityEffect(
            self.progress_content_widget
        )
        self.progress_content_widget.setGraphicsEffect(self.progress_content_effect)
        self.progress_content_effect.setOpacity(0.0)
        self.progress_placeholder = QWidget()
        self.progress_placeholder.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.progress_placeholder.setFixedHeight(self.progress_bar.height())
        self.progress_stack.addWidget(self.progress_placeholder)
        self.progress_stack.addWidget(self.progress_content_widget)
        self.progress_stack.setCurrentWidget(self.progress_placeholder)

        self.license_button.clicked.connect(self._open_license_dialog)
        self.github_button.clicked.connect(self._open_github_home)
        self.update_log_button.clicked.connect(self._open_update_log)
        self.update_button.clicked.connect(self._update_clicked)

        detail_row.addWidget(self.license_button)
        detail_row.addWidget(self.github_button)
        detail_row.addWidget(self.update_button)
        detail_row.addWidget(self.update_log_button)
        detail_row.addWidget(self.progress_container, 1)
        header_layout.addLayout(detail_row)

        self.description_label = BodyLabel("", self)
        self.description_label.setStyleSheet("color: rgba(255, 255, 255, 0.7);")
        self.description_label.setWordWrap(True)
        header_layout.addWidget(self.description_label)

    def _create_detail_button(self, text: str, icon) -> TransparentPushButton:
        button = TransparentPushButton(text, self, icon)
        button.setIconSize(QSize(18, 18))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet(self._DETAIL_BUTTON_STYLE)
        button.setFixedHeight(42)
        button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        return button

    def _open_license_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(QCoreApplication.translate("SettingInterface", "License"))
        dialog.setModal(True)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        content_label = BodyLabel(self._license_content, dialog)
        content_label.setWordWrap(True)
        configure_rich_text_label(content_label)

        scroll_area = ScrollArea(dialog)
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll_area.enableTransparentBackground()
        scroll_area.setWidget(content_label)
        scroll_area.setMinimumHeight(280)

        layout.addWidget(scroll_area)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Close, parent=dialog
        )
        button_box.rejected.connect(dialog.reject)
        layout.addWidget(button_box)

        dialog.resize(480, 280)
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()

    def _open_github_home(self):
        """
        打开当前头部信息对应的 GitHub 地址。
        """
        github_url = self._github_url or "https://github.com/overflow65537/MFW-PyQt6"
        QDesktopServices.openUrl(QUrl(github_url))

    def _apply_header_icon(self, icon_path: str | None = None) -> None:
        """加载 interface 中提供的图标路径，失败时回退到默认 logo。"""
        pixmap: QPixmap | None = None
        if icon_path and not icon_path.startswith(":"):
            candidate = Path(icon_path)
            if not candidate.is_absolute():
                candidate = Path.cwd() / candidate
            if candidate.is_file():
                pixmap = QPixmap(str(candidate))
        if pixmap is None or pixmap.isNull():
            pixmap = load_app_logo_pixmap()
        if pixmap is None:
            return
        self.icon_label.setPixmap(
            pixmap.scaled(
                72,
                72,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _open_update_log(self):
        """打开更新日志对话框"""
        # 获取项目名称，用于加载对应的更新日志
        project_name = self._get_project_name()
        release_notes = self._load_release_notes(project_name)

        if not release_notes:
            # 如果没有本地更新日志，显示提示信息
            release_notes = {
                QCoreApplication.translate(
                    "SettingInterface", "No update log"
                ): QCoreApplication.translate(
                    "SettingInterface",
                    "No update log found locally.\n\n"
                    "Please check for updates first, or visit the GitHub releases page.",
                )
            }

        # 使用 NoticeMessageBox 显示更新日志
        dialog = NoticeMessageBox(
            parent=self.window(),
            title=QCoreApplication.translate("SettingInterface", "Update Log"),
            content=release_notes,
        )
        # 隐藏"确认且不再显示"按钮，只保留确认按钮
        dialog.button_yes.hide()
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()

    def _show_progress_bar(self):
        """显示下载进度条"""
        self.progress_bar.setValue(0)
        self.progress_bar.setRange(0, 100)
        self.progress_info_label.setText("0.00/0.00 MB   0.00 MB/s")
        self._last_progress_time = perf_counter()
        self._last_downloaded_bytes = 0
        self._fade_progress_content(show=True)

    def _hide_progress_indicators(self) -> None:
        self._fade_progress_content(show=False)
        self._last_progress_time = None
        self._last_downloaded_bytes = 0

    def _create_opacity_animation(
        self,
        effect: QGraphicsOpacityEffect,
        start: float,
        end: float,
        on_finished: Callable[[], None] | None = None,
        duration: int = 220,
    ) -> QPropertyAnimation:
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(duration)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        if on_finished:
            animation.finished.connect(on_finished)
        animation.start()
        return animation

    def _fade_progress_content(self, show: bool) -> None:
        target = 1.0 if show else 0.0
        effect = self.progress_content_effect
        start = effect.opacity()
        if start == target:
            if not show:
                self.progress_stack.setCurrentWidget(self.progress_placeholder)
            return
        if self._progress_content_animation is not None:
            self._progress_content_animation.stop()
            self._progress_content_animation.deleteLater()
        if show:
            if self.progress_stack.currentWidget() != self.progress_content_widget:
                self.progress_stack.setCurrentWidget(self.progress_content_widget)
            start = 0.0
            effect.setOpacity(0.0)

        def on_finished():
            if not show:
                self.progress_stack.setCurrentWidget(self.progress_placeholder)
                self.progress_bar.setValue(0)
                self.progress_bar.setRange(0, 100)
                self.progress_info_label.setText("")
                effect.setOpacity(0.0)

        self._progress_content_animation = self._create_opacity_animation(
            effect, start, target, on_finished=on_finished
        )

    def _refresh_header_from_interface(self) -> None:
        """
        使用当前任务的 interface 数据刷新头部展示（资源信息视角）。
        """
        metadata = self.interface_data
        icon_path = metadata.get("icon", "")
        name = metadata.get("name", "")
        # 保存项目名称，用于更新日志等功能
        self.name = name if name else "MFW_CFA"
        current_version = metadata.get("version", "0.0.1")
        path = self._service_coordinator.interface_api.path
        directory = Path(path).resolve().parent if path else None
        check = (
            self.updates.version(directory, current_version, kind=UpdateKind.PROJECT)
            if directory
            else None
        )
        last_version = check.version if check and check.version else current_version
        license_value = metadata.get("license", "None License")
        github = metadata.get("github", metadata.get("url", ""))
        description = metadata.get("description", "")
        contact = metadata.get("contact", "")

        display_title = self._service_coordinator.interface_api.resolve_display_name(
            QCoreApplication.translate("SettingInterface", "ChainFlow Assistant")
        )
        self.resource_name_label.setText(display_title)
        self.resource_name_label.setToolTip(
            display_title
            or QCoreApplication.translate("SettingInterface", "ChainFlow Assistant")
        )
        # 当前版本 / 最新版本 / UI版本 / MaaFW版本 水平展示
        maafw_version = framework_version_text() or "—"
        self.version_label.setText(
            QCoreApplication.translate("SettingInterface", "Current version: ")
            + str(current_version)
            + "    "
            + QCoreApplication.translate("SettingInterface", "Latest version: ")
            + str(last_version)
            + "    "
            + QCoreApplication.translate("SettingInterface", "UI version: ")
            + str(UI_VERSION)
            + "    "
            + QCoreApplication.translate("SettingInterface", "MaaFW version: ")
            + maafw_version
        )
        self._apply_markdown_to_label(self.description_label, description)
        self._apply_markdown_to_label(
            self.contact_label, self._linkify_contact_urls(contact)
        )
        self._github_url = github
        self._license_content = license_value
        self.license_button.setText(
            QCoreApplication.translate("SettingInterface", "License")
        )
        if icon_path and not icon_path.startswith(":") and path:
            icon_path = str(Path(path).parent / icon_path)
        self._apply_header_icon(icon_path)

    def _refresh_header_as_mfw(self) -> None:
        """
        使用「MFW-ChainFlow Assistant」本体的信息刷新头部展示（宿主应用视角）。
        """
        icon_path = DEFAULT_APP_LOGO_FILE
        name = QCoreApplication.translate("SettingInterface", "MFW-ChainFlow Assistant")
        self.name = "MFW_CFA"
        # 当前版本使用 UI 本体版本号
        current_version = UI_VERSION
        license_value = "GNU Affero General Public License v3.0"
        for license in ["MFW_LICENSE", "LICENSE"]:
            if Path(license).is_file():
                try:
                    license_value = Path(license).read_text(encoding="utf-8")
                    break
                except (OSError, UnicodeError):
                    logger.exception("无法加载许可文件 %s", license)

        github = "https://github.com/overflow65537/MFW-PyQt6"
        description = QCoreApplication.translate(
            "SettingInterface",
            "MFW-ChainFlow Assistant provides a visual orchestrator for MaaFramework "
            "users, covering configuration management, scheduling, notifications and "
            "custom extensions.",
        )
        # 使用 html 格式化的联系方式，方便点击跳转
        contact = (
            "[GitHub](https://github.com/overflow65537/MFW-PyQt6)  ·  "
            "[Issues](https://github.com/overflow65537/MFW-PyQt6/issues)"
        )

        self.resource_name_label.setText(name)
        self.resource_name_label.setToolTip(name)
        # 当前版本 / 最新版本 / UI版本 / MaaFW版本 水平展示
        maafw_version = framework_version_text() or "—"
        self.version_label.setText(
            QCoreApplication.translate("SettingInterface", "Current version: ")
            + str(current_version)
            + "    "
            + QCoreApplication.translate("SettingInterface", "MaaFW version: ")
            + maafw_version
        )
        self._apply_markdown_to_label(self.description_label, description)
        self._apply_markdown_to_label(
            self.contact_label, self._linkify_contact_urls(contact)
        )
        self._github_url = github
        self._license_content = license_value
        self.license_button.setText(
            QCoreApplication.translate("SettingInterface", "License")
        )
        self._apply_header_icon(icon_path)

    def _refresh_update_header(self) -> None:
        """
        根据多资源适配开关，在「资源信息」与「MFW 信息」之间切换头部展示。

        - multi_resource_adaptation = False: 显示当前任务资源的 interface 信息
        - multi_resource_adaptation = True: 显示 MFW-ChainFlow Assistant 本体信息
        """
        self.interface_data = self._get_interface_metadata()
        if cfg.get(cfg.multi_resource_adaptation):
            self._refresh_header_as_mfw()
        else:
            self._refresh_header_from_interface()

    def _get_interface_metadata(self):
        """从服务协调器的任务服务获取 interface 数据。"""
        if not self._service_coordinator:
            return {}
        interface_data = self._service_coordinator.tasks.interface
        return interface_data or {}

    def _get_project_name(self) -> str:
        """获取当前项目名称，用于更新日志等功能。

        优先使用已保存的 self.name，如果不存在则从 interface 数据中获取。

        Returns:
            项目名称，如果无法获取则返回默认值 "MFW_CFA"
        """
        name = resolve_project_name(
            self._get_interface_metadata(),
            cached_name=getattr(self, "name", None),
        )
        self.name = name
        return name

    def _render_updates(self):
        row = self.update_model.application
        if not row:
            if self._shown_operation:
                self._shown_operation = None
                self._hide_progress_indicators()
                self._refresh_update_header()
            self.update_button.setText(
                QCoreApplication.translate("SettingInterface", "Update Now")
                if self.updates.pending()
                else QCoreApplication.translate("SettingInterface", "Update")
            )
            self.update_button.setEnabled(True)
            return
        state = row.progress
        if state.target != self._shown_operation:
            self._shown_operation = state.target
            self._show_progress_bar()
        self.update_button.setText(row.action)
        self.update_button.setEnabled(row.enabled)
        self._on_download_progress(state.received, state.total)
        if not state.active or state.cancelling:
            self.progress_info_label.setText(row.text)

    def _update_completed(self, result):
        if self.updates.closing or result.target.kind == UpdateKind.BUNDLE:
            return
        if result.target.source == UpdateSource.CHECK:
            self._on_update_check_result(result)
        elif result.outcome == UpdateOutcome.CANCELLED:
            signalBus.info_bar_requested.emit(
                "info", QCoreApplication.translate("SettingInterface", "User cancelled")
            )

    def _on_update_check_result(self, result):
        if result.outcome != UpdateOutcome.AVAILABLE or not result.version:
            return
        path = self._service_coordinator.interface_api.path
        if result.target.kind != UpdateKind.APPLICATION and (
            path is None or Path(path).resolve().parent != result.target.directory
        ):
            return
        self._refresh_update_header()
        signalBus.info_bar_requested.emit(
            "info",
            QCoreApplication.translate("SettingInterface", "New version available: ")
            + result.version,
        )

    def _load_release_notes(self, name: str) -> dict:
        """加载所有已保存的更新日志"""
        return load_release_notes(name)

    def _update_clicked(self):
        row = self.update_model.application
        if row:
            self.update_model.cancel(row)
        elif self.updates.pending():
            self.updates.install_requested.emit()
        elif not self.updates.application(UpdateSource.MANUAL) and self._github_url:
            QDesktopServices.openUrl(QUrl(self._github_url))

    def reset_resource(self):
        """重置资源：强制重新下载最新资源包（跳过版本/热更新判断）。"""
        if self.update_model.application:
            signalBus.info_bar_requested.emit(
                "warning",
                QCoreApplication.translate(
                    "SettingInterface", "Update is already running"
                ),
            )
            return

        if not cfg.get(cfg.multi_resource_adaptation) and self.updates.application(
            UpdateSource.RESET
        ):
            signalBus.info_bar_requested.emit(
                "info",
                QCoreApplication.translate(
                    "SettingInterface", "Starting Reset Resource"
                ),
            )

    def _on_download_progress(self, downloaded: int, total: int):
        """下载进度回调"""
        if total <= 0:
            self.progress_bar.setRange(0, 0)  # 不确定进度模式
            self._update_progress_info_label(downloaded, total)
            return
        self.progress_bar.setRange(0, 100)
        value = min(100, int(downloaded / total * 100))
        self.progress_bar.setValue(value)
        # 确保进度条可见（取消透明）
        self.progress_bar.setStyleSheet("")
        self._update_progress_info_label(downloaded, total)

    def _update_progress_info_label(self, downloaded: int, total: int) -> None:
        """更新进度信息标签（显示当前大小、总大小和速度）。"""
        now = perf_counter()
        elapsed = (
            None if self._last_progress_time is None else now - self._last_progress_time
        )
        # 节流刷新，减少速度抖动
        if elapsed is not None and elapsed < 0.5 and downloaded < total:
            return

        delta_bytes = max(downloaded - self._last_downloaded_bytes, 0)
        self._last_progress_time = now
        self._last_downloaded_bytes = downloaded

        speed_bytes_per_sec = 0.0
        if elapsed and elapsed > 0:
            speed_bytes_per_sec = delta_bytes / elapsed
        downloaded_mb = downloaded / (1024 * 1024)
        total_text = f"{total / (1024 * 1024):.2f}" if total > 0 else "--"
        speed_mb_per_sec = speed_bytes_per_sec / (1024 * 1024)
        self.progress_info_label.setText(
            f"{downloaded_mb:.2f}/{total_text} MB   {speed_mb_per_sec:.2f} MB/s"
        )
