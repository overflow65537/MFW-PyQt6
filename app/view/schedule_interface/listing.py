from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    CaptionLabel,
    CheckBox,
    TableWidget,
    TransparentToolButton,
)
from qfluentwidgets import (
    FluentIcon as FIF,
)

from app.common.fluent_tooltip import apply_fluent_tooltip
from app.presentation.schedule import ScheduleRow
from app.widget.motion import PAGE_MS, Transition
from app.widget.visual import (
    SECONDARY,
    SUCCESS,
    PanelCard,
    SectionTitle,
    alpha,
    color,
    set_text_color,
)


class _ScheduleTable(TableWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.arrival = Transition(self)
        self.added_row = -1

    def mark_added(self, row):
        self.added_row = row
        self.arrival.to(0, PAGE_MS, start=1 if row >= 0 else 0)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.arrival.value and 0 <= self.added_row < self.rowCount():
            rect = self.viewport().rect()
            rect.moveTop(self.rowViewportPosition(self.added_row))
            rect.setHeight(self.rowHeight(self.added_row))
            with QPainter(self.viewport()) as painter:
                painter.fillRect(rect, alpha(color(SUCCESS), 0.12 * self.arrival.value))


class ScheduleList(PanelCard):
    toggle = Signal(str, bool)
    remove = Signal(str)

    def __init__(self, supports_disabled, parent=None):
        super().__init__(parent)
        self._generation = 0
        self.pending_id: str | None = None
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        title = SectionTitle(
            QCoreApplication.translate("ScheduleInterface", "Scheduled tasks")
        )
        title.setStyleSheet("font-weight: 600; font-size: 16px;")
        layout.addWidget(title)

        self.schedule_table = _ScheduleTable(self)
        self.schedule_table.setColumnCount(9)
        self.schedule_table.setWordWrap(False)
        self.schedule_table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        header_labels = [
            QCoreApplication.translate("ScheduleInterface", "Config"),
            QCoreApplication.translate("ScheduleInterface", "Type"),
            QCoreApplication.translate("ScheduleInterface", "Pattern"),
            QCoreApplication.translate("ScheduleInterface", "Next run"),
            QCoreApplication.translate("ScheduleInterface", "Force"),
            QCoreApplication.translate("ScheduleInterface", "Reuse"),
            QCoreApplication.translate("ScheduleInterface", "Admin"),
            QCoreApplication.translate("ScheduleInterface", "Enabled"),
            QCoreApplication.translate("ScheduleInterface", "Action"),
        ]
        for col, label in enumerate(header_labels):
            header_item = QTableWidgetItem(label)
            if col in (4, 5, 6, 7, 8):
                header_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
                )
            self.schedule_table.setHorizontalHeaderItem(col, header_item)
        header = self.schedule_table.horizontalHeader()
        # Automatic sizing to a long configuration can push all actions off screen.
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(False)
        for column in (6, 7, 8):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            width = header.fontMetrics().horizontalAdvance(header_labels[column]) + 24
            self.schedule_table.setColumnWidth(column, max(56, width))
        if not supports_disabled:
            self.schedule_table.setColumnHidden(7, True)
        self.schedule_table.verticalHeader().setDefaultSectionSize(40)
        self.schedule_table.verticalHeader().setVisible(False)
        self.schedule_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.schedule_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)

        self.empty_label = CaptionLabel(
            QCoreApplication.translate("ScheduleInterface", "No schedules yet.")
        )
        set_text_color(self.empty_label, SECONDARY)
        empty_page = QWidget()
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.setContentsMargins(0, 4, 0, 4)
        empty_layout.setSpacing(0)
        empty_layout.addWidget(self.empty_label)

        table_page = QWidget()
        table_layout = QVBoxLayout(table_page)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_layout.setSpacing(0)
        table_layout.addWidget(self.schedule_table)

        self.list_body = QWidget()
        self.list_body.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum
        )
        list_layout = QVBoxLayout(self.list_body)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(0)
        list_layout.addWidget(empty_page)
        list_layout.addWidget(table_page)
        table_page.hide()
        self._list_empty_page = empty_page
        self._list_table_page = table_page
        layout.addWidget(self.list_body)

    def _resize_schedule_table(self, row_count: int) -> None:
        header_height = self.schedule_table.horizontalHeader().height()
        if header_height <= 0:
            header_height = 36
        row_height = self.schedule_table.verticalHeader().defaultSectionSize()
        frame = self.schedule_table.frameWidth() * 2
        self.schedule_table.setFixedHeight(
            header_height + row_count * row_height + frame + 2
        )

    def display(self, entries: list[ScheduleRow]) -> None:
        self._generation += 1
        self.schedule_table.setRowCount(len(entries))
        added = -1
        for row, entry in enumerate(entries):
            self._write_schedule_row(row, entry)
            if entry.entry_id == self.pending_id:
                added = row
                self.pending_id = None
        has_entries = bool(entries)
        self._list_empty_page.setVisible(not has_entries)
        self._list_table_page.setVisible(has_entries)
        if has_entries:
            self._resize_schedule_table(len(entries))
        self.schedule_table.mark_added(added)

    def _write_schedule_row(self, row: int, entry: ScheduleRow):
        text = [
            entry.name or QCoreApplication.translate("ScheduleInterface", "Unknown"),
            entry.kind,
            entry.pattern,
            entry.next_run
            or QCoreApplication.translate("ScheduleInterface", "Pending"),
            *(
                QCoreApplication.translate("ScheduleInterface", "Yes")
                if flag
                else QCoreApplication.translate("ScheduleInterface", "No")
                for flag in entry.flags
            ),
        ]
        for col, value in enumerate(text):
            item = QTableWidgetItem(value)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if col in (0, 2):
                item.setToolTip(value)
            if col >= 4:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.schedule_table.setItem(row, col, item)

        generation = self._generation
        if not self.schedule_table.isColumnHidden(7):
            check = CheckBox()
            check.setChecked(entry.enabled)

            def toggle(checked):
                # Keep the last confirmed value until the OS accepts the change.
                with QSignalBlocker(check):
                    check.setChecked(entry.enabled)
                if generation == self._generation:
                    self.toggle.emit(entry.entry_id, checked)

            check.clicked.connect(toggle)
            self.schedule_table.setCellWidget(row, 7, self._centered_cell_widget(check))

        button = TransparentToolButton(FIF.DELETE, self)
        button.setFixedSize(32, 32)
        apply_fluent_tooltip(
            button, QCoreApplication.translate("ScheduleInterface", "Delete schedule")
        )

        def remove():
            if generation == self._generation:
                self.remove.emit(entry.entry_id)

        button.clicked.connect(remove)
        self.schedule_table.setCellWidget(row, 8, self._centered_cell_widget(button))

    def _centered_cell_widget(self, child: QWidget) -> QWidget:
        wrapper = QWidget(self.schedule_table)
        wrapper.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)
        layout.addWidget(child, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addStretch(1)
        return wrapper
