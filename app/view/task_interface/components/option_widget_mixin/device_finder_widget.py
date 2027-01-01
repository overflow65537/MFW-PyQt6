from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QIcon, QPen
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget
from qfluentwidgets import FluentIcon as FIF

from app.widget.elided_combo_box import ElidedComboBox
from app.widget.loading import LoadingFeedback
from app.widget.visual import ActionButton, accent


class _SearchButton(ActionButton):
    def _postInit(self):
        super()._postInit()
        self.loading = LoadingFeedback(self)

    def _drawIcon(self, icon, painter, rect, state=QIcon.State.Off):
        if not self.loading.showing:
            return super()._drawIcon(icon, painter, rect, state)
        painter.setOpacity(1)
        pen = QPen(accent(), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        sweep = self.loading.sweep
        angle = 90
        if sweep.state() == sweep.State.Running:
            angle -= int(720 * sweep.currentLoopTime() / sweep.duration())
        painter.drawArc(rect.adjusted(1, 1, -1, -1), angle * 16, 260 * 16)


class DeviceFinderWidget(QWidget):
    no_device_found = Signal(str)
    selected = Signal(str, object)

    def __init__(self, search=None, parent=None):
        super().__init__(parent)
        self._init_ui()
        self._search = search
        self._binding = None
        self._profile = None
        self._selected = ""
        self.device_mapping = {}
        self.combo_box.currentTextChanged.connect(self._select)
        if search is not None:
            search.setParent(self)
            search.finished.connect(self._finished)

    def _init_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)

        self.combo_box = ElidedComboBox()
        self.combo_box.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        layout.addWidget(self.combo_box, stretch=1)

        self.search_button = _SearchButton(FIF.SEARCH)
        self._set_searching(False)
        self.search_button.setFixedWidth(35)
        self.search_button.clicked.connect(self._on_search_clicked)

        layout.addWidget(self.search_button)

    def bind(self, target, profile, selected):
        if self._binding != target or profile != self._profile:
            if self._search is not None:
                self._search.cancel()
            self._binding = target
            self._profile = profile
            self._set_searching(False)
            self.device_mapping = {}
        self._selected = selected
        self._render()

    def _render(self):
        with QSignalBlocker(self.combo_box):
            self.combo_box.clear()
            names = list(self.device_mapping)
            if self._selected and self._selected not in self.device_mapping:
                names.insert(0, self._selected)
            self.combo_box.addItems(names)
            self.combo_box.setCurrentIndex(self.combo_box.findText(self._selected))

    def _on_search_clicked(self):
        if (
            self._search is not None
            and self._binding
            and self._profile is not None
            and self._search.start(self._binding, self._profile)
        ):
            self._set_searching(True)

    def _set_searching(self, busy):
        button = self.search_button
        button.setEnabled(not busy)
        if busy:
            button.loading.begin()
            label = self.tr("Searching for devices")
        else:
            button.loading.end()
            label = QCoreApplication.translate(
                "ControllerSettingWidget", "Search Device"
            )
        button.setAccessibleName(label)
        button.setToolTip(label)

    def _finished(self, devices):
        self._set_searching(False)
        if not devices:
            if self._profile is not None:
                self.no_device_found.emit(self._profile.kind)
            return
        self.device_mapping = devices
        self._render()
        if not self._selected:
            # Select outside the render blocker so the form saves the device as usual.
            self.combo_box.setCurrentIndex(0)

    def _select(self, name):
        if name in self.device_mapping:
            self.selected.emit(name, self.device_mapping[name])
