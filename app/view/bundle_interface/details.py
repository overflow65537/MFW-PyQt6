from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, ScrollArea, TitleLabel

from app.common.signal_bus import signalBus
from app.desktop.bundles import BundleError
from app.utils.logger import logger
from app.utils.markdown_helper import render_markdown
from app.utils.release_notes import load_release_notes
from app.utils.rich_text_helper import apply_rich_text_html, configure_rich_text_label
from app.widget.dialogs import MessageBox
from app.widget.notice_message import NoticeMessageBox
from app.widget.visual import SECONDARY, TEXT, set_text_color


class BundleDetailWidget(QWidget):
    """Bundle 详情显示组件（右侧滚动区域内容）"""

    def __init__(self, interface_data: dict, parent=None):
        super().__init__(parent)
        self.interface_data = interface_data

        # 设置透明背景和边框
        self.setStyleSheet("background: transparent; border: none;")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(20)

        # 描述信息（来自 interface 的 description 字段）
        self._add_description_section(layout)
        # 联系方式（welcome 已在底部按钮中单独弹出）
        self._add_contact_section(layout)

        layout.addStretch()

    def _add_description_section(self, parent_layout: QVBoxLayout):
        """添加描述区域"""
        section_layout = QVBoxLayout()
        section_layout.setSpacing(8)
        section_layout.setContentsMargins(0, 0, 0, 0)

        title = TitleLabel(self.tr("Description"), self)
        set_text_color(title, TEXT)
        section_layout.addWidget(title)

        description_text = (
            self.interface_data.get("description", "")
            or self.interface_data.get("welcome", "")
            or self.tr("No description available")
        )
        description_label = BodyLabel(self)
        set_text_color(description_label, SECONDARY)
        description_label.setWordWrap(True)
        apply_rich_text_html(description_label, render_markdown(description_text))
        section_layout.addWidget(description_label)

        parent_layout.addLayout(section_layout)

    def _add_contact_section(self, parent_layout: QVBoxLayout):
        """添加联系方式区域"""
        section_layout = QVBoxLayout()
        section_layout.setSpacing(8)
        section_layout.setContentsMargins(0, 0, 0, 0)

        title = TitleLabel(self.tr("Contact"), self)
        set_text_color(title, TEXT)
        section_layout.addWidget(title)

        contact_text = self.interface_data.get("contact", "") or self.tr(
            "No contact information available"
        )
        contact_label = BodyLabel(self)
        set_text_color(contact_label, SECONDARY)
        contact_label.setWordWrap(True)
        apply_rich_text_html(contact_label, render_markdown(contact_text))
        section_layout.addWidget(contact_label)

        parent_layout.addLayout(section_layout)


class BundleDialogs:
    def __init__(self, parent, catalog):
        self.parent = parent
        self.catalog = catalog

    def show_text(self, entry, *, welcome):
        if not entry:
            return
        if welcome:
            title = QCoreApplication.translate("BundleInterface", "Welcome")
            text = entry.interface.get("welcome") or QCoreApplication.translate(
                "BundleInterface", "No welcome message for this bundle"
            )
        else:
            title = QCoreApplication.translate("BundleInterface", "License")
            text = entry.interface.get("license") or QCoreApplication.translate(
                "BundleInterface", "No license information for this bundle"
            )
        dialog = QDialog(self.parent)
        dialog.setWindowTitle(f"{title} - {entry.title}")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        label = BodyLabel(dialog)
        label.setWordWrap(True)
        if welcome:
            apply_rich_text_html(label, render_markdown(text))
        else:
            label.setText(text)
            configure_rich_text_label(label)
        area = ScrollArea(dialog)
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.enableTransparentBackground()
        area.setWidget(label)
        area.setMinimumHeight(280)
        layout.addWidget(area)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=dialog)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(
            QCoreApplication.translate("BundleInterface", "Close")
        )
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(480, 280)
        dialog.open()

    def show_log(self, entry):
        project = entry.interface.get("name") or entry.key
        notes = load_release_notes(project)
        if not notes:
            notes = {
                QCoreApplication.translate(
                    "BundleInterface", "No update log"
                ): QCoreApplication.translate(
                    "BundleInterface",
                    "No update log found locally for this bundle.\n\n"
                    "Please check for updates first, or visit the GitHub releases page.",
                )
            }
        dialog = NoticeMessageBox(
            parent=self.parent.window(),
            title=QCoreApplication.translate("BundleInterface", "Update Log")
            + f" - {entry.title}",
            content=notes,
        )
        dialog.button_yes.hide()
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()

    def confirm_removal(self, key):
        try:
            plan = self.catalog.plan_removal(key)
        except BundleError as exc:
            signalBus.info_bar_requested.emit("error", str(exc))
            return
        if plan.related:
            message = QCoreApplication.translate(
                "BundleInterface",
                "Are you sure you want to delete bundle '{}'?\n\n"
                "The following configurations using this bundle will also be deleted:\n"
                "{}",
            ).format(plan.title, "\n".join(f"  - {name}" for _, name in plan.related))
        else:
            message = QCoreApplication.translate(
                "BundleInterface", "Are you sure you want to delete bundle '{}'?"
            ).format(plan.title)
        dialog = MessageBox(
            QCoreApplication.translate("BundleInterface", "Delete Bundle"),
            message,
            self.parent,
        )
        dialog.accepted.connect(lambda: self._remove(plan))
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()

    def _remove(self, plan):
        try:
            self.catalog.remove(plan)
        except BundleError as exc:
            signalBus.info_bar_requested.emit("error", str(exc))
        except (RuntimeError, OSError, ValueError):
            logger.exception("无法删除资源包 %s", plan.key)
            signalBus.info_bar_requested.emit(
                "warning",
                QCoreApplication.translate(
                    "BundleInterface", "The resource is in use. Please try again later."
                ),
            )
        else:
            signalBus.info_bar_requested.emit(
                "success",
                QCoreApplication.translate(
                    "BundleInterface",
                    "Bundle '{}' and {} related configuration(s) deleted successfully",
                ).format(plan.title, len(plan.related)),
            )
