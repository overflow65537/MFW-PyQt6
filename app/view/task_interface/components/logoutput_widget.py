from collections import deque
from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QFont, QIcon, QPainter, QPen, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    FluentIcon as FIF,
)
from qfluentwidgets import (
    PushButton,
    ScrollArea,
    qconfig,
)

from app.common.signal_bus import signalBus
from app.desktop.coordinator import ServiceCoordinator
from app.presentation.task.logs import RuntimeLogBinding
from app.utils.logger import logger
from app.view.task_interface.components.log_format import display_level, format_message
from app.view.task_interface.components.log_item_widget import (
    LOG_PADDING,
    LOG_ROW_HEIGHT,
    THUMBNAIL_SIZE,
    LogItemData,
    LogItemWidget,
    LogThumbnails,
)
from app.view.task_interface.components.monitor_widget import MonitorWidget
from app.view.task_interface.components.panel_splitter import (
    PANEL_SECTION_SPACING,
    panel_column_margins,
)
from app.widget.loading import LoadingFeedback
from app.widget.motion import Transition, can_animate, preferences
from app.widget.visual import (
    ERROR,
    TEXT,
    WARNING,
    PanelCard,
    SectionIcon,
    SectionTitle,
    alpha,
    color,
)

_ROW_SPACING = 10
_ROW_PITCH = LOG_ROW_HEIGHT + _ROW_SPACING


class _LogPlaceholders(QWidget):
    """One noninteractive drawing surface, bounded by the available viewport."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.loading = LoadingFeedback(self)
        self.rows = 0
        self.hide()

    def reserve(self, height, rendered, pending):
        capacity = (height + _ROW_SPACING) // _ROW_PITCH
        rows = min(pending, max(0, capacity - rendered))
        if rows == self.rows:
            return
        self.rows = rows
        if not rows:
            self.loading.end()
            self.hide()
            return
        self.setFixedHeight(rows * _ROW_PITCH - _ROW_SPACING)
        self.show()
        if self.loading.started is None:
            self.loading.begin()

    def paintEvent(self, event):
        if not self.loading.showing:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            brush = self.loading.brush(QRectF(self.rect()))
            x = LOG_PADDING + THUMBNAIL_SIZE.width() + 8
            width = max(0, self.width() - x - LOG_PADDING)
            for i in range(self.rows):
                y = i * _ROW_PITCH
                painter.setBrush(alpha(color(TEXT), 0.035))
                painter.drawRoundedRect(
                    QRectF(0, y, self.width(), LOG_ROW_HEIGHT), 8, 8
                )
                painter.setBrush(brush)
                painter.drawRoundedRect(
                    QRectF(
                        LOG_PADDING,
                        y + LOG_PADDING,
                        THUMBNAIL_SIZE.width(),
                        THUMBNAIL_SIZE.height(),
                    ),
                    5,
                    5,
                )
                for dy, length, height in (
                    (12, 0.48, 11),
                    (32, 0.82, 10),
                    (52, 0.24, 7),
                ):
                    painter.drawRoundedRect(
                        QRectF(x, y + dy, width * length, height), 3, 3
                    )


class _ArchiveButton(PushButton):
    def _postInit(self):
        self.mark = Transition(self)

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.mark.value:
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(alpha(color(ERROR), self.mark.value), 2))
                painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 4, 4)


class _RecentLog(Transition):
    """A single clock for the newest visible entry, even during a burst."""

    def __init__(self, panel):
        super().__init__(panel)
        self.item = None
        self.pending = False

    def clear(self):
        self.settle()
        self.item = None
        self.pending = False

    def show_latest(self, item):
        if self.pending and item.isVisible() and not item.visibleRegion().isEmpty():
            self.clear()
            self.item = item
            self.to(0, 150, start=1)

    def _draw(self, value):
        self.value = value
        if self.item is not None:
            self.item.highlight(value)


class LogoutputWidget(QWidget):
    """
    日志输出组件
    """

    def __init__(
        self,
        service_coordinator: ServiceCoordinator,
        preview_feed=None,
        parent=None,
    ):
        super().__init__(parent)
        self.service_coordinator = service_coordinator
        self._placeholder_icon = QIcon()
        # 级别颜色映射（随主题自动更新）
        self._level_color: dict[str, str] = {}
        self._log_items: list[LogItemWidget] = []
        self._pending_rows = deque()
        self._replay_timer = QTimer(self)
        self._replay_timer.setSingleShot(True)
        self._replay_timer.timeout.connect(self._render_batch)
        self._thumbnails = LogThumbnails(self)
        self._thumbnails.ready.connect(self._thumbnail_ready)
        self._pending_scroll_to_bottom = False
        self._scroll_to_bottom_retry_count = 0
        self._recent = _RecentLog(self)
        self._user_event_filter_installed = False
        self._init_log_output()
        self.log_list_layout.addStretch()
        self._apply_theme_colors()
        qconfig.themeChanged.connect(self._apply_theme_colors)
        preferences().changed.connect(self._apply_theme_colors)
        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(*panel_column_margins("log"))
        self.main_layout.setSpacing(PANEL_SECTION_SPACING)

        # 添加监控预览（镜像主监控页画面）
        if self.service_coordinator and preview_feed is not None:
            # 监控标题栏
            monitor_title_layout = QHBoxLayout()
            monitor_title_layout.setContentsMargins(0, 0, 0, 0)
            monitor_title_layout.setSpacing(8)

            self.monitor_title_icon = SectionIcon(FIF.VIDEO, self)
            self.monitor_title_icon.setFixedSize(QSize(22, 22))
            self.monitor_title_label = SectionTitle(self.tr("Monitor"))
            self.monitor_title_label.setStyleSheet("font-size: 20px;")
            monitor_title_layout.addWidget(
                self.monitor_title_icon, 0, Qt.AlignmentFlag.AlignVCenter
            )
            monitor_title_layout.addWidget(
                self.monitor_title_label, 1, Qt.AlignmentFlag.AlignVCenter
            )

            self.main_layout.addLayout(monitor_title_layout)

            # 创建监控卡片外壳（和日志组件一样的外壳包裹）
            # 16:9比例，宽度344px，高度 = 344 * 9 / 16 = 194px
            self._monitor_width = 344
            self._monitor_height = 194

            self.monitor_card = PanelCard()
            self.monitor_card.setClickEnabled(False)
            self.monitor_card.setBorderRadius(8)
            self.monitor_card.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            self.monitor_card.setMinimumWidth(0)
            self.monitor_card.setMaximumHeight(16777215)

            # 创建监控组件
            self.monitor_widget = MonitorWidget(preview_feed, self)

            # 将监控组件添加到卡片中
            monitor_card_layout = QVBoxLayout(self.monitor_card)
            monitor_card_layout.setContentsMargins(0, 0, 0, 0)
            monitor_card_layout.addWidget(
                self.monitor_widget, 0, Qt.AlignmentFlag.AlignTop
            )

            self.main_layout.addWidget(self.monitor_card, 0)
            self._sync_monitor_card_size()

        self.main_layout.addLayout(self.log_output_title_layout)
        self.main_layout.addWidget(self.log_output_widget, 1)
        if preview_feed is not None:
            self.main_layout.setStretch(0, 0)
            self.main_layout.setStretch(1, 0)
            self.main_layout.setStretch(2, 0)
            self.main_layout.setStretch(3, 1)
        else:
            self.main_layout.setStretch(0, 0)
            self.main_layout.setStretch(1, 1)

        self.logs = RuntimeLogBinding(
            service_coordinator.runtime,
            service_coordinator.view_signals,
            self,
            task_panel=True,
        )
        self.logs.reset.connect(self._replace_logs)
        self.logs.added.connect(self._on_runtime_log_entry)
        self.logs.image_changed.connect(self._on_image_changed)
        self.logs.bind()
        service_coordinator.view_signals.config_changed.connect(self._refresh_log_icon)
        signalBus.log_zip_started.connect(self._on_zip_started)
        signalBus.log_zip_finished.connect(self._on_zip_finished)

    def _on_zip_started(self):
        self.generate_log_zip_button.setEnabled(False)

    def _on_zip_finished(self):
        self.generate_log_zip_button.setEnabled(True)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._sync_monitor_card_size()

    def _content_available_width(self) -> int:
        left_margin, _, right_margin, _ = panel_column_margins("log")
        content_width = self.contentsRect().width()
        return max(content_width - left_margin - right_margin, 0)

    def _sync_monitor_card_size(self) -> None:
        if not getattr(self, "monitor_card", None):
            return
        available_width = self._content_available_width()
        if available_width <= 0:
            return
        height = max(int(available_width * 9 / 16), 1)
        if self._monitor_width == available_width and self._monitor_height == height:
            return
        self._monitor_width = available_width
        self._monitor_height = height
        self.monitor_card.setFixedSize(available_width, height)
        if hasattr(self, "monitor_widget"):
            self.monitor_widget.set_preview_bounds(available_width, height)

    def _apply_theme_colors(self, *_):
        """根据当前主题调整日志文本颜色"""
        base_text_color = self._resolve_base_text_color()
        self._recent.clear()
        self._level_color = {
            "INFO": base_text_color,
            "WARNING": color(WARNING).name(),
            "ERROR": color(ERROR).name(),
            "CRITICAL": color(ERROR).name(),
        }
        self._refresh_log_colors()

    def _refresh_log_colors(self):
        """主题变化时刷新已有日志颜色"""
        base_color = self._resolve_base_text_color()
        for item in self._log_items:
            level = item.level
            color = self._level_color.get(
                level, self._level_color.get("INFO", base_color)
            )
            item.apply_theme(base_text_color=base_color, level_color=color)

    def _resolve_base_text_color(self) -> str:
        return color(TEXT).name()

    def _init_log_output(self):
        """初始化日志输出区域"""
        self._log_output_title()
        self.log_scroll_area = ScrollArea()
        self.log_scroll_area.setWidgetResizable(True)
        self.log_scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.log_scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.log_scroll_area.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.log_scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.log_scroll_area.setStyleSheet("background: transparent; border: none;")
        self.log_scroll_area.viewport().setStyleSheet(
            "background: transparent; border: none;"
        )

        # 容器：纵向列表布局（每条日志是一个独立控件）
        self.log_container = QWidget()
        self.log_list_layout = QVBoxLayout(self.log_container)
        self.log_list_layout.setContentsMargins(0, 0, 0, 0)
        self.log_list_layout.setSpacing(_ROW_SPACING)
        self.log_list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._placeholders = _LogPlaceholders(self.log_container)
        self.log_list_layout.addWidget(self._placeholders)
        self.log_scroll_area.viewport().installEventFilter(self)
        font = QFont("Microsoft YaHei", 11)
        self.log_container.setFont(font)
        self.log_scroll_area.setWidget(self.log_container)
        scroll_bar = self.log_scroll_area.verticalScrollBar()
        if scroll_bar is not None:
            scroll_bar.rangeChanged.connect(self._on_log_scroll_range_changed)

        # 日志卡片
        self.log_output_widget = PanelCard()
        self.log_output_widget.setClickEnabled(False)
        self.log_output_widget.setBorderRadius(8)
        self.log_output_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.log_output_widget.setMinimumWidth(0)

        # 卡片内容布局（含标题与滚动区域）
        content_widget = QWidget()
        content_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.log_output_layout = QVBoxLayout(content_widget)
        self.log_output_layout.setContentsMargins(10, 10, 10, 10)
        self.log_output_layout.setSpacing(8)
        self.log_scroll_area.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.log_output_layout.addWidget(self.log_scroll_area, 1)

        card_layout = QVBoxLayout(self.log_output_widget)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.addWidget(content_widget, 1)

    def _log_output_title(self):
        """初始化日志输出标题"""

        # 日志输出标题（图标 + 文案）
        self.log_output_title_icon = SectionIcon(FIF.COMMAND_PROMPT, self)
        self.log_output_title_icon.setFixedSize(QSize(22, 22))
        self.log_output_title = SectionTitle(self.tr("Log Output"))

        # 设置字体大小
        self.log_output_title.setStyleSheet("font-size: 20px;")

        # 生成日志压缩包按钮
        self.generate_log_zip_button = _ArchiveButton(self.tr("Export logs"), self)
        self.generate_log_zip_button.setIcon(FIF.FEEDBACK)
        self.generate_log_zip_button.setIconSize(QSize(18, 18))

        # 日志输出区域标题栏总体布局
        self.log_output_title_layout = QHBoxLayout()
        self.log_output_title_layout.setContentsMargins(0, 0, 0, 0)
        self.log_output_title_layout.setSpacing(8)
        self.log_output_title_layout.addWidget(
            self.log_output_title_icon, 0, Qt.AlignmentFlag.AlignVCenter
        )
        self.log_output_title_layout.addWidget(
            self.log_output_title, 1, Qt.AlignmentFlag.AlignVCenter
        )
        self.log_output_title_layout.addWidget(self.generate_log_zip_button)

        # 交互信号：由组件发射，外部处理
        self.generate_log_zip_button.clicked.connect(signalBus.request_log_zip)

    def _replace_logs(self, entries) -> None:
        self._refresh_log_icon()
        self._clear_log_widgets()
        self._pending_rows.extend(entries[-self.logs.visible_limit :])
        if len(self._pending_rows) <= 3:
            while self._pending_rows:
                self._add_log_row(self._pending_rows.popleft())
        else:
            self._reserve_rows()
            self._replay_timer.start(0)

    def _reserve_rows(self):
        self._placeholders.reserve(
            self.log_scroll_area.viewport().height(),
            len(self._log_items),
            len(self._pending_rows),
        )

    def _render_batch(self):
        # Start with the latest entries, preserving chronological order on screen.
        deadline = monotonic() + 0.005
        while self._pending_rows:
            self._add_log_row(self._pending_rows.pop(), prepend=True)
            if monotonic() >= deadline:
                break
        self._reserve_rows()
        if self._pending_rows:
            self._replay_timer.start(0)

    def clear_log(self):
        self.logs.clear()

    def _clear_log_widgets(self):
        """Clear only rendered widgets while switching runtime contexts."""
        self._replay_timer.stop()
        self._pending_rows.clear()
        self._reserve_rows()
        self._thumbnails.clear()
        self._recent.clear()
        self._finish_log_zip_attention_effect()
        for widget in self._log_items:
            self.log_list_layout.removeWidget(widget)
            widget.retire()
        self._log_items.clear()

    def _on_runtime_log_entry(self, entry) -> None:
        if (
            self._pending_rows
            and len(self._pending_rows) + len(self._log_items)
            >= self.logs.visible_limit
        ):
            self._pending_rows.popleft()
        self._add_log_row(entry)
        self._reserve_rows()
        if self._log_items[-1].level in {"ERROR", "CRITICAL"}:
            self._start_log_zip_attention_effect()
        self._recent.pending = can_animate(self)

    def _start_log_zip_attention_effect(self):
        if not self.isVisible() or self._user_event_filter_installed:
            return
        self.generate_log_zip_button.mark.to(0.68, 150, start=1.0)
        self._install_user_event_filter()

    def _finish_log_zip_attention_effect(self):
        if self._user_event_filter_installed:
            self._remove_user_event_filter()
            self.generate_log_zip_button.mark.to(0, start=0)

    def hideEvent(self, event):
        self._finish_log_zip_attention_effect()
        self._recent.clear()
        super().hideEvent(event)

    def _install_user_event_filter(self) -> None:
        app = QApplication.instance()
        if app is None or self._user_event_filter_installed:
            return
        app.installEventFilter(self)
        self._user_event_filter_installed = True

    def _remove_user_event_filter(self) -> None:
        app = QApplication.instance()
        if app is None or not self._user_event_filter_installed:
            return
        app.removeEventFilter(self)
        self._user_event_filter_installed = False

    def eventFilter(self, obj, event):
        if event is None:
            return False
        if (
            event.type() == QEvent.Type.Resize
            and obj is self.log_scroll_area.viewport()
        ):
            self._reserve_rows()
        if self._user_event_filter_installed and event.type() in {
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.Wheel,
            QEvent.Type.KeyPress,
            QEvent.Type.TouchBegin,
        }:
            self._finish_log_zip_attention_effect()
        return super().eventFilter(obj, event)

    def _on_image_changed(self, old, png):
        # A row can already have been recycled by the time encoding finishes.
        self._thumbnails.discard(old)
        for index, entry in enumerate(self._pending_rows):
            if entry.pending_image is old or entry.image_bytes is old:
                self._pending_rows[index] = replace(
                    entry, pending_image=None, image_bytes=png
                )
        thumbnail = None
        for item in self._log_items:
            data = item.data
            if data.pending_image is old or data.image_bytes is old:
                if png and thumbnail is None:
                    thumbnail = self._thumbnails.request(png)
                item.set_image(png, thumbnail)

    def _thumbnail_ready(self, png, thumbnail):
        for item in self._log_items:
            if item.data.image_bytes is png:
                item.set_image(png, thumbnail)

    def _add_log_row(self, entry, *, prepend=False):
        level = display_level(entry.level, entry.text)
        message, rich = format_message(entry.text, self._level_color["INFO"])
        previous = (
            self._log_items[0 if prepend else -1].data if self._log_items else None
        )
        # Consecutive entries commonly share one immutable PNG. Reuse just
        # the existing thumbnail, keeping no pixmap cache after eviction.
        thumbnail = (
            previous.thumbnail
            if previous and previous.image_bytes is entry.image_bytes
            else self._thumbnails.request(entry.image_bytes)
        )
        data = LogItemData(
            level=level,
            task_name=entry.task_name or self.tr("System"),
            message=message,
            has_rich_content=rich,
            timestamp=entry.timestamp,
            image_bytes=entry.image_bytes,
            pending_image=entry.pending_image,
            thumbnail=thumbnail,
        )

        # Keep the existing rows in order. Only an evicted, idle row can be
        # reused. A pending mouse release must never open a different image.
        limit = self.logs.visible_limit
        item = None
        while len(self._log_items) >= limit:
            oldest = self._log_items.pop(0)
            if oldest.data.image_bytes is not entry.image_bytes and not any(
                row.data.image_bytes is oldest.data.image_bytes
                for row in self._log_items
            ):
                self._thumbnails.discard(oldest.data.image_bytes)
            if self._recent.item is oldest:
                self._recent.clear()
            self.log_list_layout.removeWidget(oldest)
            if item is None and oldest.can_reuse():
                item = oldest
            else:
                oldest.retire()

        if item is None:
            item = LogItemWidget(
                data,
                placeholder_icon=self._placeholder_icon,
                parent=self.log_container,
            )
        else:
            item.set_data(data, placeholder_icon=self._placeholder_icon)
        index = 0 if prepend else len(self._log_items)
        self.log_list_layout.insertWidget(index + 1, item)
        self._log_items.insert(index, item)
        base = self._level_color["INFO"]
        item.apply_theme(
            base_text_color=base, level_color=self._level_color.get(level, base)
        )
        self._scroll_to_bottom()

    def _scroll_to_bottom(self):
        """自动滚动到底部（布局/富文本渲染完成后再滚动）。"""
        if not self._log_items:
            return
        if self._pending_scroll_to_bottom:
            return
        self._pending_scroll_to_bottom = True
        self._scroll_to_bottom_retry_count = 3
        QTimer.singleShot(0, self, self._perform_scroll_to_bottom)

    def _perform_scroll_to_bottom(self) -> None:
        if not self._log_items:
            self._pending_scroll_to_bottom = False
            return

        last_item = self._log_items[-1]
        self.log_scroll_area.ensureWidgetVisible(last_item, 0, 0)

        v_bar = self.log_scroll_area.verticalScrollBar()
        if v_bar:
            v_bar.setValue(v_bar.maximum())

        self._recent.show_latest(last_item)
        if self._scroll_to_bottom_retry_count > 0:
            self._scroll_to_bottom_retry_count -= 1
            QTimer.singleShot(0, self, self._perform_scroll_to_bottom)
            return

        self._pending_scroll_to_bottom = False
        self._recent.pending = False

    def _on_log_scroll_range_changed(self, _minimum: int, maximum: int) -> None:
        """滚动区域高度变化后补一次滚动，避免新日志被挡在视口外。"""
        if not self._pending_scroll_to_bottom:
            return
        v_bar = self.log_scroll_area.verticalScrollBar()
        if v_bar:
            v_bar.setValue(maximum)

    def _refresh_log_icon(self):
        """Reload on binding or resource change, including same-path updates."""
        try:
            for path in self.service_coordinator.interface_api.log_icons():
                if path.is_file():
                    icon = QIcon(str(path))
                    if not icon.isNull():
                        self._placeholder_icon = icon
                        return
        except (OSError, ValueError) as exc:
            logger.debug("加载日志占位图标失败: %s", exc)
        self._placeholder_icon = QApplication.windowIcon()
