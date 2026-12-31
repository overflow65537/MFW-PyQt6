"""Window placement and native title-bar layout."""

import sys

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.common.config import cfg
from app.utils.logger import logger


def restore_geometry(window):
    screens = QApplication.screens()
    if cfg.get(cfg.remember_window_geometry):
        value = cfg.get(cfg.last_window_geometry)
        if value:
            try:
                x, y, width, height = map(int, value.split(","))
            except (ValueError, AttributeError):
                logger.warning("无法解析保存的窗口位置 %s", value)
            else:
                rect = QRect(x, y, width, height)
                if rect.isValid() and any(
                    screen.availableGeometry().intersects(rect) for screen in screens
                ):
                    window.setGeometry(rect)
                    return
    if screens:
        center = screens[0].availableGeometry().center()
        window.move(center - window.rect().center())


def remember_geometry(window):
    if cfg.get(cfg.remember_window_geometry):
        geo = window.normalGeometry() if window.isMaximized() else window.geometry()
        cfg.set(
            cfg.last_window_geometry,
            f"{geo.x()},{geo.y()},{geo.width()},{geo.height()}",
        )


def adjust_macos_title_bar(window):
    """在 macOS 上将窗口按钮移动到左侧并居中标题。"""
    if sys.platform != "darwin":
        return

    title_bar = getattr(window, "titleBar", None)
    if title_bar is None:
        return

    # qfluentwidgets 的 TitleBar 在不同版本/不同实现里，布局属性命名可能不同；
    # 这里做“尽量适配、缺失则降级”的处理，避免直接访问不存在的字段。
    h_layout = getattr(title_bar, "hBoxLayout", None)
    if not isinstance(h_layout, QHBoxLayout):
        maybe_layout = title_bar.layout() if hasattr(title_bar, "layout") else None
        h_layout = maybe_layout if isinstance(maybe_layout, QHBoxLayout) else None
    if not isinstance(h_layout, QHBoxLayout):
        return

    btn_layout = getattr(title_bar, "buttonLayout", None)
    v_layout = getattr(title_bar, "vBoxLayout", None)

    def _clear_layout(layout):
        """移除 layout 内所有项（不销毁控件实例本身）。"""
        while layout.count():
            item = layout.takeAt(0)
            if item is None:
                continue
            child_layout = item.layout()
            child_widget = item.widget()
            if child_layout:
                _clear_layout(child_layout)
            elif child_widget:
                # 从布局中摘出来，后续会重新 addWidget
                child_widget.setParent(title_bar)

    # 获取系统按钮（不同版本可能缺少其中某个）
    buttons = []
    for name in ("closeBtn", "minBtn", "maxBtn"):
        btn = getattr(title_bar, name, None)
        if btn is not None:
            buttons.append(btn)
    if not buttons:
        return

    # 调整按钮布局为 macOS 顺序：关闭、最小化、最大化
    if not isinstance(btn_layout, QHBoxLayout):
        btn_layout = QHBoxLayout()
    _clear_layout(btn_layout)
    # macOS 风格：按钮组距离左侧与顶部/底部会留出一定空隙，不要贴边
    btn_layout.setContentsMargins(6, 6, 6, 6)
    btn_layout.setSpacing(6)
    btn_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
    # macOS 左侧红黄绿：关闭、最小化、最大化
    # 如果 objectName 不可靠，就按 close/min/max 的属性名顺序兜底
    ordered = []
    for attr in ("closeBtn", "minBtn", "maxBtn"):
        b = getattr(title_bar, attr, None)
        if b is not None and b in buttons:
            ordered.append(b)
    if not ordered:
        ordered = buttons
    for btn in ordered:
        btn_layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)

    # 把关键对象挂到 title_bar 上，后续 resize/style/font 变化时可重新计算占位宽度
    title_bar._macos_btn_layout = btn_layout
    title_bar._macos_ordered_buttons = ordered

    mirror_placeholder = getattr(title_bar, "_macos_mirror_placeholder", None)
    if mirror_placeholder is None:
        mirror_placeholder = QWidget(title_bar)
        title_bar._macos_mirror_placeholder = mirror_placeholder
    mirror_placeholder.setSizePolicy(
        QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred
    )

    def _update_mirror_placeholder_width():
        """让右侧占位宽度≈左侧按钮区宽度，从而保证 icon+标题真实居中。"""
        bl = getattr(title_bar, "_macos_btn_layout", None)
        ph = getattr(title_bar, "_macos_mirror_placeholder", None)
        ordered_buttons = getattr(title_bar, "_macos_ordered_buttons", None) or []
        if not isinstance(bl, QHBoxLayout) or ph is None:
            return

        mirror_width = bl.sizeHint().width()
        try:
            mirror_width = max(
                mirror_width,
                sum(b.sizeHint().width() for b in ordered_buttons)
                + bl.spacing() * max(0, len(ordered_buttons) - 1)
                + bl.contentsMargins().left()
                + bl.contentsMargins().right(),
            )
        except (AttributeError, RuntimeError):
            logger.debug("无法计算标题栏按钮宽度，使用布局建议宽度")

        ph.setFixedWidth(max(0, int(mirror_width)))

    # 先更新一次（并延迟到下一轮事件循环再更新一次，确保 sizeHint/layout 已稳定）
    _update_mirror_placeholder_width()
    QTimer.singleShot(0, title_bar, _update_mirror_placeholder_width)

    # 安装一次事件过滤器：窗口大小/DPI/样式/字体变化时保持居中
    if getattr(title_bar, "_macos_mirror_updater", None) is None:

        class _MacOSMirrorUpdater(QObject):
            def eventFilter(self, obj, event):
                et = event.type()
                if et in (
                    QEvent.Type.Resize,
                    QEvent.Type.LayoutRequest,
                    QEvent.Type.StyleChange,
                    QEvent.Type.FontChange,
                    QEvent.Type.ScreenChangeInternal,
                ):
                    QTimer.singleShot(0, title_bar, _update_mirror_placeholder_width)
                return False

        updater = _MacOSMirrorUpdater(title_bar)
        title_bar.installEventFilter(updater)
        title_bar._macos_mirror_updater = updater

    # 中间标题区域：尽量使用 titleBar 自带的 iconLabel/titleLabel，缺失则降级
    icon_label = getattr(title_bar, "iconLabel", None)
    title_label = getattr(title_bar, "titleLabel", None)

    center_widget = getattr(title_bar, "_macos_center_widget", None)
    center_layout = getattr(title_bar, "_macos_center_layout", None)
    if center_widget is None or center_layout is None:
        center_layout = QHBoxLayout()
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(6)
        center_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        center_widget = QWidget(title_bar)
        center_widget.setLayout(center_layout)
        center_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        title_bar._macos_center_widget = center_widget
        title_bar._macos_center_layout = center_layout
    else:
        _clear_layout(center_layout)

    if icon_label is not None:
        center_layout.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignVCenter)
    if title_label is not None:
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        center_layout.addWidget(title_label, 0, Qt.AlignmentFlag.AlignVCenter)

    _clear_layout(h_layout)
    # macOS 风格：标题栏内容整体左右留白更明显一些
    h_layout.setContentsMargins(12, 0, 12, 0)
    h_layout.setSpacing(8)
    h_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

    if isinstance(v_layout, QVBoxLayout):
        _clear_layout(v_layout)
        v_layout.setContentsMargins(0, 0, 0, 0)
        v_layout.setSpacing(0)
        v_layout.addLayout(btn_layout)
        v_layout.addStretch(1)
        h_layout.addLayout(v_layout, 0)
    else:
        # 老版本/自定义 TitleBar 可能没有 vBoxLayout：直接把按钮布局放到左侧
        h_layout.addLayout(btn_layout, 0)

    h_layout.addStretch(1)
    h_layout.addWidget(center_widget, 0, Qt.AlignmentFlag.AlignCenter)
    h_layout.addStretch(1)
    h_layout.addWidget(mirror_placeholder, 0, Qt.AlignmentFlag.AlignVCenter)
