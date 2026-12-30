"""Qt mode switches submit a request; rejected clicks never write preferences."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from core_case import CoreCase
from PySide6.QtWidgets import QApplication
from qfluentwidgets import FluentIcon, SwitchSettingCard

from app.common.config import cfg
from app.desktop.facade.runtime_facade import RuntimeFacade
from app.desktop.instances import InstanceManager
from app.desktop.signals import ViewSignalBus
from app.view.setting_interface.setting_interface import SettingInterface


class ModeChanges(CoreCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.write()
        self.events = ViewSignalBus()
        self.manager = InstanceManager(
            self.repo, self.events, activate=Mock(), refresh=Mock()
        )
        self.addAsyncCleanup(self.manager.close)
        self.runtime = RuntimeFacade(lambda: self.manager.get("A"), self.manager)
        self.current = {}
        self.saved = self.root / "mode.txt"
        self.saved.write_text("unchanged")
        self.changes = []

        def update(item, value):
            self.current[id(item)] = value
            self.saved.write_text(str(value))
            self.changes.append((item, value))

        self.enterContext(
            patch.object(
                cfg, "get", side_effect=lambda item: self.current.get(id(item), False)
            )
        )
        self.enterContext(patch.object(cfg, "set", side_effect=update))
        self.page = page = SimpleNamespace(
            tr=str,
            multi_instance_card=SwitchSettingCard(FluentIcon.SETTING, "Multi-instance"),
            multi_resource_adaptation_card=SwitchSettingCard(
                FluentIcon.SETTING, "Resources"
            ),
            _service_coordinator=SimpleNamespace(runtime=self.runtime, enable_multi_resource=Mock()),
            _mode_busy=Mock(),
            reset_resource_card=Mock(),
            _confirm_enable_multi_resource=Mock(return_value=True),
            _refresh_update_header=Mock(),
        )
        page._render_modes = lambda *_: SettingInterface._render_modes(page)
        page.multi_instance_card.checkedChanged.connect(
            lambda checked: SettingInterface._on_multi_instance_changed(page, checked)
        )
        page.multi_resource_adaptation_card.checkedChanged.connect(
            lambda checked: SettingInterface._on_multi_resource_adaptation_changed(
                page, checked
            )
        )
        self.events.runtime_state_changed.connect(page._render_modes)
        self.events.mode_changed.connect(page._render_modes)
        page._render_modes()
        self.assertFalse(self.changes)

    async def test_foreground_and_background_lock_both_directions_until_last_release(
        self,
    ):
        cards = self.page.multi_instance_card, self.page.multi_resource_adaptation_card
        running = set()
        with patch.object(self.manager, "running", side_effect=lambda: list(running)):
            for multi in (True, False):
                self.current[id(cfg.multi_instance_enabled)] = multi
                running.update("AB")
                for target in "AB":
                    self.events.runtime_state_changed.emit(target, "finishing")
                    assert not any(card.isEnabled() for card in cards)
                    cards[0].setChecked(not multi)
                    cards[1].setChecked(True)
                    assert cards[0].isChecked() == multi
                    assert not cards[1].isChecked()
                    running.remove(target)
                self.events.runtime_state_changed.emit("B", "idle")
                assert all(card.isEnabled() for card in cards)
                assert not self.changes
        assert self.saved.read_text() == "unchanged"
        self.page._confirm_enable_multi_resource.assert_not_called()
        self.page._service_coordinator.enable_multi_resource.assert_not_called()

    async def test_recheck_after_dialog_and_prevent_new_starts_during_migration(self):
        running = []
        with patch.object(self.manager, "running", return_value=running):

            def confirm():
                running.append("B")
                return True

            self.page._confirm_enable_multi_resource.side_effect = confirm
            self.page.multi_resource_adaptation_card.setChecked(True)
            assert not self.changes
            assert self.saved.read_text() == "unchanged"
            self.page._service_coordinator.enable_multi_resource.assert_not_called()
            running.clear()
            assert not self.page.multi_resource_adaptation_card.isChecked()

        with self.manager.migrating_resources():
            assert not self.runtime.can_change_modes()
            assert self.manager.snapshot("A").unavailable == "migrating"
            # Like a reentrant request delivered during a nested Qt event loop.
            admission = self.manager.start_result("A")
            try:
                admission.send(None)
            except StopIteration as finished:
                self.assertEqual(finished.value.reason, "migrating")
            else:
                self.fail("An admission ran while the migration was in progress")

        assert self.runtime.can_change_modes()
        self.current[id(cfg.multi_resource_adaptation)] = True
        self.page._render_modes()
        assert not self.page.multi_resource_adaptation_card.isEnabled()
        self.page.reset_resource_card.setEnabled.assert_called_with(False)
        self.page.multi_resource_adaptation_card.setChecked(False)
        assert self.page.multi_resource_adaptation_card.isChecked()
        self.page._service_coordinator.enable_multi_resource.assert_not_called()

    async def test_cancel_and_migration_exception_do_not_change_preference(self):
        self.page._confirm_enable_multi_resource.return_value = False
        self.page.multi_resource_adaptation_card.setChecked(True)
        assert not self.changes
        with self.assertRaises(OSError):
            with self.manager.migrating_resources():
                raise OSError
        assert self.runtime.can_change_modes()
        assert not self.changes
