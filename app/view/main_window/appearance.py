"""Native visual effects and the background image belong to the window."""

from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication
from qfluentwidgets import BodyLabel, Theme, isDarkTheme, qconfig

from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.utils.logger import logger
from app.view.main_window.panel_backdrop import WallpaperEffect
from app.widget.motion import preferences


class _Wallpaper(BodyLabel):
    """Keep the original pixmap. Temper only backgrounds that obscure window text."""

    shade: QColor | None = None

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.shade:
            with QPainter(self) as painter:
                painter.fillRect(self.rect(), self.shade)


class WindowBackground(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.original = None
        self.label = _Wallpaper(window)
        self._extremes = (0, 255)
        qconfig.themeChanged.connect(self._refresh_shade)
        preferences().changed.connect(self._refresh_shade)
        self.label.setObjectName("appBackgroundLabel")
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.opacity = WallpaperEffect(self.label, cfg.get(cfg.blurRadius))
        cfg.blurRadius.valueChanged.connect(self.opacity.set_radius)
        self.label.setGraphicsEffect(self.opacity)
        self.set_opacity(cfg.get(cfg.background_image_opacity))
        self.load(cfg.get(cfg.background_image_path))
        signalBus.background_image_changed.connect(self.load)
        signalBus.background_opacity_changed.connect(self.set_opacity)

    def set_opacity(self, value):
        try:
            opacity = float(value)
        except (TypeError, ValueError):
            opacity = 100
        self.opacity.setOpacity(max(0, min(100, opacity)) / 100)
        self._refresh_shade()

    @Slot()
    def _refresh_shade(self):
        # Bound the brightest channel (or distance from white). Include the
        # user's opacity so low-opacity backgrounds need no further tint.
        dark = isDarkTheme()
        self.opacity.set_dark(dark)
        low, high = self._extremes
        opacity = self.opacity.opacity()
        source = (high if dark else 255 - low) * opacity
        base = (38 if dark else 10) * (1 - opacity)
        limit = 74 if dark else 42
        shade = None
        if preferences().high_contrast:
            shade = self.window.palette().window().color()
        elif source + base > limit:
            shade = QColor("#000000" if dark else "#ffffff")
            shade.setAlphaF(1 - (limit - base) / source)
        self.label.shade = shade
        self.label.update()

    def load(self, path):
        path = str(path or "").strip()
        pixmap = QPixmap(path) if path and Path(path).is_file() else None
        if pixmap is None or pixmap.isNull():
            if path:
                logger.warning("无法加载背景图 %s", path)
            self.original = None
            self.opacity.invalidate()
            self.label.clear()
            self.label.hide()
            return
        # The cover and its panel crop use the same logical window bounds,
        # including when Qt inferred a scale factor from an @2x file name.
        pixmap.setDevicePixelRatio(1.0)
        self.original = pixmap
        # Sample once on load, never on each resize, animation or paint.
        sample = (
            pixmap.scaled(64, 40).toImage().convertToFormat(QImage.Format.Format_RGB888)
        )
        channels = bytes(sample.constBits())
        self._extremes = min(channels), max(channels)
        self._refresh_shade()
        self.resize()
        self.label.show()

    def resize(self):
        self.label.setGeometry(self.window.rect())
        if self.original:
            self.opacity.invalidate()
            self.label.setPixmap(
                self.original.scaled(
                    self.window.size(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.label.lower()


class WindowTheme(QObject):
    """Use Qt's native color scheme event so no blocking theme thread needs termination."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._closed = False
        # Fluent changes text immediately. A crossfade of the window underneath
        # translucent panels would briefly pair it with the previous theme.
        background = getattr(window, "backgroundColorAni", None)
        if background is not None:
            background.setDuration(0)
        signalBus.micaEnableChanged.connect(self.set_mica)
        hints = QApplication.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(self.follow_system)
        else:
            app = QApplication.instance()
            if isinstance(app, QApplication):
                app.paletteChanged.connect(self.follow_system)

    @Slot()
    def follow_system(self):
        if self._closed or cfg.get(cfg.themeMode) != Theme.AUTO:
            return
        previous = qconfig.theme
        qconfig.theme = Theme.AUTO
        if previous != qconfig.theme:
            cfg.themeChanged.emit(Theme.AUTO)

    def after_show(self):
        # FluentWindow enables Mica on Windows 11 in its own constructor.
        # Restore an explicit opt-out as well as an enabled preference.
        QTimer.singleShot(0, self, self._apply_mica)

    def _apply_mica(self):
        self.set_mica(cfg.get(cfg.micaEnabled))

    def set_mica(self, enabled):
        if self._closed:
            return
        try:
            self.window.setMicaEffectEnabled(bool(enabled))
        except (OSError, RuntimeError, AttributeError, TypeError) as exc:
            logger.warning("无法设置 Mica 效果 %s", exc)
            if enabled:
                cfg.set(cfg.micaEnabled, False)
                self.set_mica(False)

    def on_theme_changed(self):
        if self.window.isMicaEffectEnabled():
            QTimer.singleShot(100, self, self._reapply_mica)

    def _reapply_mica(self):
        if self._closed or not self.window.isMicaEffectEnabled():
            return
        try:
            self.window.windowEffect.setMicaEffect(self.window.winId(), isDarkTheme())
        except (OSError, RuntimeError, AttributeError, TypeError) as exc:
            logger.warning("主题切换后重设 Mica 失败 %s", exc)
            self.set_mica(False)

    def close(self):
        self._closed = True
