from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsBlurEffect,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import BodyLabel, ScrollArea

from app.common import __version__ as version_meta
from app.common.config import cfg
from app.common.signal_bus import signalBus
from app.desktop.contracts import EditorTarget
from app.desktop.coordinator import ServiceCoordinator
from app.presentation.dashboard import DashboardViewModel
from app.utils.asset_paths import load_app_logo_pixmap
from app.utils.maafw_version import framework_version_text
from app.view.dashboard_interface.actions import DashboardActions
from app.view.dashboard_interface.release import LatestRelease
from app.view.dashboard_interface.surface import (
    LiquidGlassHeroCard,
    build_dashboard_stylesheet,
    hero_palette,
)
from app.widget.marquee_label import OptionLabel
from app.widget.motion import preferences

UI_VERSION = getattr(version_meta, "__version__", "v0.0.1")


class DashboardInterface(QWidget):
    def __init__(
        self,
        service_coordinator: ServiceCoordinator,
        *,
        open_task: Callable[[], None] | None = None,
        start_task: Callable[[EditorTarget], None] | None = None,
        open_monitor: Callable[[], None] | None = None,
        open_schedule: Callable[[], None] | None = None,
        open_setting: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent=parent)
        self.setObjectName("DashboardInterface")
        self.model = DashboardViewModel(service_coordinator, self)
        self._start_task = start_task
        self.action_layout = DashboardActions(
            open_task=open_task,
            start_task=self._start,
            open_monitor=open_monitor,
            open_schedule=open_schedule,
            open_setting=open_setting,
        )
        self._hero_card: QFrame | None = None
        self._hero_cover_stage: QFrame | None = None
        self._hero_cover_backdrop: BodyLabel | None = None
        self._hero_cover_label: BodyLabel | None = None
        self._hero_cover_pixmap: QPixmap | None = None
        self.title_label: OptionLabel
        self._hero_cover_needs_refresh = True

        self._init_ui()
        preferences().changed.connect(self._apply_hero_text)
        self.model.changed.connect(self._refresh_resource)
        self.model.notes_changed.connect(self.release.render_note)
        signalBus.home_cover_image_changed.connect(self._on_home_cover_image_changed)

    def _init_ui(self) -> None:
        self.setStyleSheet(build_dashboard_stylesheet())
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        scroll = ScrollArea(self)
        scroll.setObjectName("V5DashboardScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        root.addWidget(scroll)

        content = QWidget(self)
        content.setObjectName("V5DashboardContent")
        scroll.setWidget(content)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(16)

        layout.addWidget(self._build_hero_card())
        self.release = LatestRelease(self.model.state.note, self)
        layout.addWidget(self.release)
        layout.addLayout(self.action_layout)
        layout.addStretch(1)

    def _build_hero_card(self) -> QWidget:
        card = LiquidGlassHeroCard(self)
        card.setObjectName("V5HeroCard")
        card.setFixedHeight(210)
        card.installEventFilter(self)
        self._hero_card = card

        box = QHBoxLayout(card)
        box.setContentsMargins(28, 26, 28, 24)
        box.setSpacing(18)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(6)

        hero_title = self.model.state.title or self.tr("ChainFlow Assistant")
        title = OptionLabel(hero_title, card)
        title.setObjectName("V5HeroTitle")
        title.ensurePolished()
        fm = QFontMetrics(title.font())
        title.setFixedHeight(min(80, max(48, fm.ascent() + fm.descent() + 10)))
        title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        title.setWordWrap(False)
        title.setMarqueeConfig(speed_px_per_sec=32.0, interval_ms=30, pause_ms=1200)
        title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        title.setToolTip(hero_title)
        text_col.addWidget(title)
        self.title_label = title

        subtitle = BodyLabel(
            self.model.state.subtitle or self.tr("A More Modern Console Interface"),
            card,
        )
        subtitle.setObjectName("V5HeroSubtitle")
        subtitle.setWordWrap(True)
        subtitle.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        text_col.addWidget(subtitle)
        self.subtitle_label = subtitle
        text_col.addStretch(1)

        version = BodyLabel(self._format_hero_version_text(), card)
        version.setObjectName("V5HeroVersion")
        version.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        text_col.addWidget(version)
        self.version_label = version
        box.addLayout(text_col, 7)

        cover_stage = QFrame(card)
        cover_stage.setObjectName("V5HeroImageStage")
        cover_stage.setFixedSize(300, 150)
        cover_stage.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        cover_stage.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        cover_stage.installEventFilter(self)
        self._hero_cover_stage = cover_stage

        backdrop = BodyLabel(cover_stage)
        backdrop.setObjectName("V5HeroImageBackdrop")
        backdrop.setAlignment(Qt.AlignmentFlag.AlignCenter)
        backdrop.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        backdrop.hide()
        blur = QGraphicsBlurEffect(backdrop)
        blur.setBlurRadius(28)
        backdrop.setGraphicsEffect(blur)
        self._hero_cover_backdrop = backdrop

        cover = BodyLabel(cover_stage)
        cover.setObjectName("V5HeroImage")
        cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cover.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        cover.hide()
        self._hero_cover_label = cover

        box.addStretch(1)
        box.addWidget(
            cover_stage, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self._apply_hero_cover(cfg.get(cfg.home_cover_image_path) or "")

        return card

    def _start(self):
        self.model.start(self._start_task)

    def _refresh_resource(self, resource):
        title = resource.title or self.tr("ChainFlow Assistant")
        self.title_label.setText(title)
        self.title_label.setToolTip(title)
        self.subtitle_label.setText(
            resource.subtitle or self.tr("A More Modern Console Interface")
        )
        self.version_label.setText(self._format_hero_version_text())
        self.release.render_note(resource.note)
        self._hero_cover_needs_refresh = True
        if self.isVisible():
            self._on_home_cover_image_changed(cfg.get(cfg.home_cover_image_path) or "")

    def _format_hero_version_text(self) -> str:
        version = self.model.state.version or self.tr("(unknown)")
        maafw_version = framework_version_text() or self.tr("(unknown)")
        return (
            self.tr("Framework Version")
            + f" {maafw_version}  ·  "
            + self.tr("Resource Version")
            + f" {version}  ·  UI {UI_VERSION}"
        )

    def _apply_hero_cover(self, image_path: str) -> None:
        if (
            self._hero_cover_label is None
            or self._hero_cover_backdrop is None
            or self._hero_cover_stage is None
            or self._hero_card is None
        ):
            return

        for path in self.model.state.cover_candidates(image_path):
            if path.is_file():
                pixmap = QPixmap(str(path))
                if not pixmap.isNull():
                    break
        else:
            pixmap = load_app_logo_pixmap()
        if pixmap is None or pixmap.isNull():
            self._clear_hero_cover()
            return

        self._hero_cover_pixmap = pixmap
        self._hero_cover_stage.show()
        self._apply_hero_palette(pixmap.toImage())
        self._update_hero_cover_layout()

    def _clear_hero_cover(self) -> None:
        self._hero_cover_pixmap = None
        if self._hero_cover_label is not None:
            self._hero_cover_label.clear()
            self._hero_cover_label.hide()
        if self._hero_cover_backdrop is not None:
            self._hero_cover_backdrop.clear()
            self._hero_cover_backdrop.hide()
        if self._hero_cover_stage is not None:
            self._hero_cover_stage.hide()
        self._apply_hero_palette(None)

    def _apply_hero_palette(self, image: QImage | None) -> None:
        if self._hero_card is None or self._hero_cover_stage is None:
            return

        if image is None or image.isNull():
            start = QColor("#47302d")
            middle = QColor("#7f5f59")
            end = QColor("#6e544f")
        else:
            start, middle, end = self._extract_cover_palette(image)

        self._hero_ink, stops = hero_palette((start, middle, end))
        self._apply_hero_text()

        border = self._mix_colors(middle, QColor("#ffffff"), 0.18)
        stage_fill = self._mix_colors(end, QColor("#ffffff"), 0.12)
        stage_border = self._mix_colors(end, QColor("#ffffff"), 0.30)
        image_fill = self._mix_colors(start, QColor("#101318"), 0.58)

        if isinstance(self._hero_card, LiquidGlassHeroCard):
            left, center, right = stops
            self._hero_card.set_palette(left, center, right, border)

        self._hero_cover_stage.setStyleSheet(
            "\n".join(
                [
                    "QFrame#V5HeroImageStage {",
                    f"    border: 1px solid {self._color_to_rgba(stage_border, 0.72)};",
                    f"    background-color: {self._color_to_rgba(stage_fill, 0.24)};",
                    "}",
                    "QLabel#V5HeroImage {",
                    f"    border: 1px solid {self._color_to_rgba(QColor('#ffffff'), 0.18)};",
                    f"    background-color: {self._color_to_rgba(image_fill, 0.34)};",
                    "}",
                ]
            )
        )

    def _apply_hero_text(self):
        ink = (
            self.palette().windowText().color()
            if preferences().high_contrast
            else self._hero_ink
        )
        for label in (self.title_label, self.subtitle_label, self.version_label):
            label.setTextColor(ink, ink)

    def _update_hero_cover_layout(self) -> None:
        if (
            self._hero_cover_stage is None
            or self._hero_cover_backdrop is None
            or self._hero_cover_label is None
            or self._hero_cover_pixmap is None
        ):
            return

        stage_rect = self._hero_cover_stage.contentsRect().adjusted(10, 10, -10, -10)
        if stage_rect.width() <= 0 or stage_rect.height() <= 0:
            return

        backdrop_rect = stage_rect.adjusted(4, 4, -4, -4)
        image_rect = stage_rect.adjusted(18, 14, -18, -14)
        if image_rect.width() <= 0 or image_rect.height() <= 0:
            return

        backdrop = self._hero_cover_pixmap.scaled(
            backdrop_rect.size(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._hero_cover_backdrop.setGeometry(backdrop_rect)
        self._hero_cover_backdrop.setPixmap(backdrop)
        self._hero_cover_backdrop.lower()
        self._hero_cover_backdrop.show()

        image = self._hero_cover_pixmap.scaled(
            image_rect.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pos_x = image_rect.x() + max(0, (image_rect.width() - image.width()) // 2)
        pos_y = image_rect.y() + max(0, (image_rect.height() - image.height()) // 2)
        self._hero_cover_label.setGeometry(pos_x, pos_y, image.width(), image.height())
        self._hero_cover_label.setPixmap(image)
        self._hero_cover_label.raise_()
        self._hero_cover_label.show()

    def _extract_cover_palette(self, image: QImage) -> tuple[QColor, QColor, QColor]:
        sample = image.convertToFormat(QImage.Format.Format_RGB32).scaled(
            36,
            36,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        start = self._tune_color(
            self._average_image_color(sample, 0.0, 0.55, 0.0, 1.0),
            saturation_factor=0.92,
            lightness_shift=-52,
        )
        middle = self._tune_color(
            self._average_image_color(sample, 0.15, 0.85, 0.0, 1.0),
            saturation_factor=1.08,
            lightness_shift=-18,
        )
        end = self._tune_color(
            self._average_image_color(sample, 0.55, 1.0, 0.0, 1.0),
            saturation_factor=1.2,
            lightness_shift=4,
        )
        return start, middle, end

    def _average_image_color(
        self,
        image: QImage,
        x_start: float,
        x_end: float,
        y_start: float,
        y_end: float,
    ) -> QColor:
        width = image.width()
        height = image.height()
        if width <= 0 or height <= 0:
            return QColor("#445b89")

        start_x = max(0, min(width - 1, int(width * x_start)))
        end_x = max(start_x + 1, min(width, int(width * x_end)))
        start_y = max(0, min(height - 1, int(height * y_start)))
        end_y = max(start_y + 1, min(height, int(height * y_end)))

        red = 0
        green = 0
        blue = 0
        count = 0
        for pos_y in range(start_y, end_y):
            for pos_x in range(start_x, end_x):
                color = image.pixelColor(pos_x, pos_y)
                red += color.red()
                green += color.green()
                blue += color.blue()
                count += 1

        if count == 0:
            return QColor("#445b89")
        return QColor(red // count, green // count, blue // count)

    def _tune_color(
        self,
        color: QColor,
        *,
        saturation_factor: float,
        lightness_shift: int,
    ) -> QColor:
        hue = color.hslHue()
        saturation = color.hslSaturation()
        lightness = color.lightness()
        alpha = color.alpha()
        if hue < 0:
            hue = 210
        saturation = max(36, min(255, int(saturation * saturation_factor)))
        lightness = max(24, min(210, lightness + lightness_shift))
        return QColor.fromHsl(hue, saturation, lightness, alpha)

    def _mix_colors(self, first: QColor, second: QColor, ratio: float) -> QColor:
        ratio = max(0.0, min(1.0, ratio))
        inv_ratio = 1.0 - ratio
        return QColor(
            int(first.red() * inv_ratio + second.red() * ratio),
            int(first.green() * inv_ratio + second.green() * ratio),
            int(first.blue() * inv_ratio + second.blue() * ratio),
        )

    def _color_to_rgba(self, color: QColor, alpha: float = 1.0) -> str:
        bounded_alpha = max(0.0, min(1.0, alpha))
        alpha_value = round(bounded_alpha * 255)
        return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha_value})"

    def _on_home_cover_image_changed(self, path: str) -> None:
        self._apply_hero_cover(path)
        self._hero_cover_needs_refresh = False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._hero_cover_needs_refresh or self._hero_cover_pixmap is None:
            self._hero_cover_needs_refresh = False
            self._apply_hero_cover(cfg.get(cfg.home_cover_image_path) or "")

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            watched in (self._hero_card, self._hero_cover_stage)
            and event.type() == QEvent.Type.Resize
            and self._hero_cover_label is not None
        ):
            if self._hero_cover_pixmap is None:
                self._apply_hero_cover(cfg.get(cfg.home_cover_image_path) or "")
            else:
                self._update_hero_cover_layout()
        return super().eventFilter(watched, event)
