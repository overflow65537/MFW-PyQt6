from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import ToolButton

from app.view.task_interface.components.elided_combo_box import ElidedComboBox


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

        self.search_button = ToolButton(FIF.SEARCH)
        self.search_button.setFixedWidth(35)
        self.search_button.clicked.connect(self._on_search_clicked)

        layout.addWidget(self.search_button)

    def bind(self, target, profile, selected):
        if self._binding != target or profile != self._profile:
            self._search.cancel()
            self._binding = target
            self._profile = profile
            self.search_button.setEnabled(True)
            self.device_mapping = {}
        self._selected = selected
        self._render()

    def _render(self):
        with QSignalBlocker(self.combo_box):
            self.combo_box.clear()
            names = list(self.device_mapping)
            if self._selected not in names:
                names.insert(0, self._selected)
            self.combo_box.addItems(names)
            self.combo_box.setCurrentIndex(names.index(self._selected))

    def _on_search_clicked(self):
        if self._binding and self._search.start(self._binding, self._profile):
            self.search_button.setEnabled(False)

    def _finished(self, devices):
        self.search_button.setEnabled(True)
        if not devices:
            self.no_device_found.emit(self._profile.kind)
            return
        self.device_mapping = devices
        self._render()

    def _select(self, name):
        if name in self.device_mapping:
            self.selected.emit(name, self.device_mapping[name])
