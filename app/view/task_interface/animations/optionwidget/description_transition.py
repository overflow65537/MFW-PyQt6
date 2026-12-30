from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QVariantAnimation
from PySide6.QtWidgets import QSplitter, QWidget

from app.widget.motion import can_animate, preferences


class DescriptionTransitionAnimator(QObject):
    """Animate only the existing splitter. Manual positioning wins over late images."""

    def __init__(
        self,
        splitter: QSplitter,
        target_widget: QWidget,
        content_widget: QWidget | None = None,
        duration: int = 220,
        max_ratio: float = 0.5,
        min_height: int = 90,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent or splitter)
        self.splitter = splitter
        self.target_widget = target_widget
        self.content_widget = content_widget
        self.max_ratio = max_ratio
        self.min_height = min_height
        self._is_expanded = target_widget.isVisible()
        self._manual = False
        self._animation_total = max(splitter.height(), 1)
        self._size_animation = QVariantAnimation(self)
        self._size_animation.setDuration(duration)
        self._size_animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._size_animation.valueChanged.connect(self._apply_splitter_sizes)
        self._size_animation.finished.connect(self._finish)
        self._handle = splitter.handle(1)
        self._handle.installEventFilter(self)
        splitter.installEventFilter(self)
        splitter.splitterMoved.connect(self._manual_resize)
        preferences().changed.connect(self._settle)

    def set_max_ratio(self, ratio):
        self.max_ratio = max(0.0, min(1.0, ratio))

    def begin_selection(self):
        self._manual = False

    def is_expanded(self):
        return self._is_expanded

    def expand(self):
        self._resize(True)

    def update_size(self):
        if self._is_expanded and not self._manual:
            self._resize(True)

    def collapse(self):
        if self._is_expanded:
            self._resize(False)

    def set_visible_immediate(self, visible):
        self._size_animation.stop()
        self._is_expanded = visible
        self._manual = False
        self._finish()

    def _resize(self, visible):
        self._size_animation.stop()
        self._is_expanded = visible
        if not can_animate(self.splitter):
            self._finish()
            return
        start = 0 if self.target_widget.isHidden() else self._current_description_size()
        if visible:
            self.target_widget.show()
        self._animation_total = self._measure_total_height()
        goal = self._calculate_target_height(self._animation_total) if visible else 0
        if start == goal:
            self._finish()
            return
        self._size_animation.setStartValue(start)
        self._size_animation.setEndValue(goal)
        self._apply_splitter_sizes(start)
        self._size_animation.start()

    def _apply_splitter_sizes(self, value):
        height = max(int(value), 0)
        self.splitter.setSizes([max(self._animation_total - height, 0), height])

    def _finish(self):
        self.target_widget.setVisible(self._is_expanded)
        self._animation_total = self._measure_total_height()
        height = (
            self._calculate_target_height(self._animation_total)
            if self._is_expanded
            else 0
        )
        self._apply_splitter_sizes(height)

    def _settle(self):
        if self._size_animation.state() == QVariantAnimation.State.Running:
            self._size_animation.stop()
            self._finish()

    def _manual_resize(self):
        if self._is_expanded:
            self._manual = True
            self._size_animation.stop()
        else:
            self._settle()

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self._handle and kind == QEvent.Type.MouseButtonPress:
            self._manual_resize()
        elif obj is self.splitter and kind in (QEvent.Type.Hide, QEvent.Type.Resize):
            self._settle()
        return False

    def _calculate_target_height(self, total_height: int) -> int:
        """根据内容实际高度计算目标高度，受最大比例限制"""
        # 获取内容实际需要的高度
        if self.content_widget:
            # 获取父容器的可用宽度来计算文本换行后的实际高度
            parent_width = self.splitter.width()
            if parent_width <= 0:
                parent_width = 400  # 默认宽度

            # 减去边距（左右各10px + 滚动条宽度约20px）
            available_width = parent_width - 40

            # 使用 heightForWidth 获取给定宽度下文本的实际高度
            # 这个方法会考虑换行，比 sizeHint 更准确
            content_height = self.content_widget.heightForWidth(available_width)

            # 如果 heightForWidth 返回 -1（不支持），回退到 sizeHint
            if content_height <= 0:
                content_height = self.content_widget.sizeHint().height()

            # 加上额外边距（标题约30px + 内边距上下各10px + 卡片边距等）
            extra_margin = 70
            desired_height = content_height + extra_margin
        else:
            # 如果没有内容控件，使用目标控件的 sizeHint
            desired_height = self.target_widget.sizeHint().height()

        # 计算最大允许高度（按比例限制）
        max_height = int(total_height * self.max_ratio)

        # 目标高度：内容实际需要的高度，但不超过最大限制，且不小于最小高度
        target = max(self.min_height, min(desired_height, max_height))
        return min(target, total_height)

    def _measure_total_height(self) -> int:
        height = max(self.splitter.height(), 1)
        sizes = self.splitter.sizes()
        if height <= 0 and sizes:
            height = sum(sizes)
        return max(height, 1)

    def _current_description_size(self) -> int:
        sizes = self.splitter.sizes()
        return sizes[1] if len(sizes) > 1 else 0
