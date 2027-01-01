from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QRect
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget
from qfluentwidgets import Theme

from app.common.config import cfg
from app.view.main_window.appearance import WindowBackground, WindowTheme
from app.view.main_window.geometry import remember_geometry, restore_geometry
from app.view.main_window.navigation import WindowNavigation
from app.view.main_window.tray import WindowTray


class _Window(QWidget):
    def __init__(self):
        super().__init__()
        self.stackedWidget = QStackedWidget(self)
        self.navigationInterface = Mock()

    def addSubInterface(self, page, *_args, **_kwargs):
        return self.stackedWidget.addWidget(page)


@pytest.fixture
def shell():
    app = QApplication.instance() or QApplication([])
    window = _Window()
    yield window
    window.deleteLater()
    QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
    app.processEvents()


def test_initial_last_route_and_sidebar_user_visits(shell):
    routes = WindowNavigation(shell, shell.stackedWidget.setCurrentWidget)
    pages = {}
    for key in ("home", "task", "setting", "monitor", "test"):
        pages[key] = QWidget()
        routes.add(key, pages[key], None, key)
    visits = []
    routes.visited.connect(lambda: visits.append(shell.stackedWidget.currentWidget()))
    with patch.object(cfg, "get", side_effect=["last", "task", "unknown"]):
        routes.open_initial()
        assert shell.stackedWidget.currentWidget() is pages["task"]
        routes.open_initial()
        assert shell.stackedWidget.currentWidget() is pages["home"]
    routes.on_task_start()
    assert shell.stackedWidget.currentWidget() is pages["task"]
    assert not visits
    routes.open("monitor", user_navigation=True)
    routes.on_task_start()
    assert shell.stackedWidget.currentWidget() is pages["monitor"]
    assert visits == [pages["monitor"]]
    with patch.object(cfg, "set") as save:
        routes.remember()
        routes.open("test")
        routes.remember()
        save.assert_called_once_with(cfg.last_active_page, "monitor")


def test_dynamic_bundle_route_uses_page_object_name_once(shell):
    routes = WindowNavigation(shell, shell.stackedWidget.setCurrentWidget)
    routes.add("setting", QWidget(), None, "setting")
    page = QWidget()
    page.setObjectName("BundleInterface")
    routes.show_bundles(page, "Bundle")
    routes.show_bundles(page, "Bundle")
    bar = shell.navigationInterface
    bar.removeWidget.assert_called_with("announcement_button")
    bar.insertItem.assert_called_once()
    assert bar.insertItem.call_args.args[1] == page.objectName()
    bar.insertItem.call_args.kwargs["onClick"]()
    assert shell.stackedWidget.currentWidget() is page


def test_geometry_restore_and_reject_off_screen(shell):
    shell.resize(320, 240)
    area = QApplication.primaryScreen().availableGeometry()
    rect = QRect(area.x() + 5, area.y() + 7, 260, 210)
    saved = f"{rect.x()},{rect.y()},{rect.width()},{rect.height()}"
    with (
        patch.object(
            cfg, "get", side_effect=[True, saved, True, True, "999999,999999,20,20"]
        ),
        patch.object(cfg, "set") as save,
    ):
        restore_geometry(shell)
        assert shell.geometry() == rect
        remember_geometry(shell)
        save.assert_called_once_with(cfg.last_window_geometry, saved)
        restore_geometry(shell)
        assert area.contains(shell.geometry().center())


def test_background_reloads_and_fits(shell, tmp_path):
    bg = WindowBackground(shell)
    image = QPixmap(100, 50)
    image.fill()
    path = tmp_path / "image.png"
    assert image.save(str(path))
    bg.load(path)
    shell.resize(200, 180)
    bg.resize()
    assert bg.label.geometry() == shell.rect()
    assert bg.label.pixmap().width() == 360
    bg.set_opacity(125)
    assert bg.opacity.opacity() == 1
    bg.load("")
    assert bg.label.isHidden() and bg.original is None


@pytest.mark.parametrize("dark", [False, True])
def test_extreme_wallpaper_protects_text_but_preserves_source_and_opacity(
    shell, tmp_path, dark
):
    from PySide6.QtGui import QColor

    from app.widget.visual import TEXT, luminance

    with patch("app.view.main_window.appearance.isDarkTheme", return_value=dark):
        bg = WindowBackground(shell)
        image = QPixmap(60, 60)
        original = QColor("#ffffff" if dark else "#000000")
        image.fill(original)
        path = tmp_path / "wall.png"
        assert image.save(str(path))
        bg.load(path)
        bg.set_opacity(100)
        shell.show()
        QApplication.processEvents()
        pixel = shell.grab().toImage().pixelColor(30, 30)
        low, high = sorted((luminance(QColor(TEXT[dark])), luminance(pixel)))
        assert (high + 0.05) / (low + 0.05) >= 4.5
        assert bg.opacity.opacity() == 1
        assert bg.original is not None
        assert bg.original.toImage().pixelColor(30, 30) == original
        bg.set_opacity(10)
        assert bg.label.shade is None and bg.opacity.opacity() == 0.1


def test_tray_keeps_hidden_window_reachable_and_closing_prevents_recreation(shell):
    tray = WindowTray(shell)
    with (
        patch("app.view.main_window.tray.sys") as platform,
        patch("app.view.main_window.tray.QSystemTrayIcon") as new_icon,
    ):
        platform.platform = "win32"
        shell.show()
        tray.hide()
        assert not shell.isVisible()
        tray._setting_changed(False)
        assert shell.isVisible()
        new_icon.return_value.hide.assert_called_once()
        tray.close()
        tray.hide()
        assert shell.isVisible()
        assert not tray.notify("late")
        new_icon.assert_called_once()


@pytest.mark.parametrize("enabled", [False, True])
def test_show_restores_saved_mica_even_when_fluent_defaults_to_on(shell, enabled):
    shell.setMicaEffectEnabled = Mock()
    theme = WindowTheme(shell)
    with (
        patch.object(cfg, "get", return_value=enabled),
        patch.object(cfg, "set") as save,
    ):
        theme.after_show()
        QApplication.processEvents()
        shell.setMicaEffectEnabled.assert_called_once_with(enabled)
        save.assert_not_called()
        theme.after_show()
        theme.close()
        QApplication.processEvents()
        shell.setMicaEffectEnabled.assert_called_once_with(enabled)


def test_manual_theme_does_not_change_on_system_event_and_mica_can_fail(shell):
    theme = WindowTheme(shell)
    with (
        patch.object(cfg, "get", return_value=Theme.DARK),
        patch("app.view.main_window.appearance.qconfig") as config,
    ):
        theme.follow_system()
        assert not config.mock_calls
    shell.setMicaEffectEnabled = Mock(side_effect=[OSError(), None])
    with patch.object(cfg, "set") as save:
        theme.set_mica(True)
        save.assert_called_once_with(cfg.micaEnabled, False)
        shell.setMicaEffectEnabled.assert_called_with(False)
    theme.close()
    theme.set_mica(True)
    assert shell.setMicaEffectEnabled.call_count == 2
