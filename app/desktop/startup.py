"""The desktop owns one startup intent, independent of page and selection lifetime."""

from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, Signal

from app.common.config import cfg
from app.desktop.contracts import UpdateKind, UpdateOutcome, UpdateSource
from app.desktop.installer import install_pending
from app.ipc.protocol import IpcCommand, IpcRequest
from app.utils.local_update import AttemptsExceeded, pending_update
from app.utils.logger import logger
from app.utils.version_policy import is_auto_update_permitted


@dataclass(frozen=True, slots=True)
class StartupIntent:
    config_id: str
    direct: bool
    auto_run: bool
    application: bool
    bundles: bool
    multi: bool

    @classmethod
    def read(cls, coordinator, direct, config_id):
        interface = coordinator.tasks.interface

        def allowed(item):
            return is_auto_update_permitted(
                config_enabled=bool(cfg.get(item)), interface=interface
            )

        multi = bool(cfg.get(cfg.multi_resource_adaptation))
        return cls(
            config_id or coordinator.configs.current_config_id,
            direct,
            direct or bool(cfg.get(cfg.run_after_startup)),
            allowed(cfg.auto_update),
            multi and allowed(cfg.bundle_auto_update),
            multi,
        )


@dataclass(frozen=True, slots=True)
class RestartPrompt:
    key: str
    auto_accept: bool
    startup: bool
    operation_id: str
    package: Path
    timestamp: int


class StartupFlow(QObject):
    """Continue only on the matching batch or explicit restart decision."""

    prompt_requested = Signal(object)
    run_accepted = Signal()
    exit_requested = Signal()
    notice = Signal(str, str)

    def __init__(self, coordinator, dispatcher):
        super().__init__()
        self.coordinator = coordinator
        self.dispatcher = dispatcher
        self.updates = coordinator.updates
        self.updates.batch_finished.connect(self._completed)
        self.updates.install_requested.connect(self.install_now)
        self.intent = None
        self.prompt = None
        self.waiting_for = None
        self.outcome = ""
        self._closed = False
        self._ready = False
        self._initializing = None

    @property
    def closed(self):
        return self._closed or self.dispatcher.shutting_down or self.updates.closing

    def schedule(self, loop, *, direct, config_id):
        if self._initializing is not None:
            return

        async def begin():
            try:
                await self.dispatcher.wait_idle()
                if not self.closed:
                    self.start(StartupIntent.read(self.coordinator, direct, config_id))
            except Exception as exc:  # noqa: BLE001 - refuse ambiguous startup
                self.outcome = "initialization_failed"
                logger.exception("启动流程失败")
                self.notice.emit("error", str(exc))

        self._initializing = loop.create_task(begin(), name="desktop-startup")

    def start(self, intent: StartupIntent):
        if self.intent is not None or self.closed:
            return
        self.intent = intent
        logger.info(
            "桌面启动目标 %s, 自动运行 %s, 程序更新 %s, 资源更新 %s",
            intent.config_id,
            intent.auto_run,
            intent.application,
            intent.bundles,
        )
        if intent.config_id != self.coordinator.configs.current_config_id:
            self.outcome = "configuration_not_selected"
            self.notice.emit(
                "error",
                self.tr("Unable to activate configuration: {}").format(
                    intent.config_id
                ),
            )
            return
        pending = self._pending()
        if intent.application:
            if pending:
                self._ask(pending, startup=True, auto_accept=True)
                return
            self.waiting_for = uuid4().hex
            self.updates.application(UpdateSource.STARTUP, batch_id=self.waiting_for)
            return
        self._bundles()

    def _bundles(self):
        if self.closed or self.outcome:
            return
        if self.intent.bundles:
            self.waiting_for = uuid4().hex
            self.updates.bundles(
                UpdateSource.STARTUP,
                self.coordinator.bundle_entries(),
                batch_id=self.waiting_for,
            )
        else:
            self._ready = True
            self._finish()

    def _completed(self, batch):
        if self.closed:
            return
        startup = batch.source == UpdateSource.STARTUP
        if startup:
            if (
                self.outcome
                or not self.waiting_for
                or self.waiting_for != batch.batch_id
            ):
                return
            self.waiting_for = None
            if batch.skipped:
                logger.info("跳过资源 %s", batch.skipped)
            if batch.kind == UpdateKind.BUNDLE:
                self._ready = True
                self._finish()
                return
        if batch.kind == UpdateKind.BUNDLE or batch.source == UpdateSource.CHECK:
            return
        for result in batch.results:
            if result.outcome == UpdateOutcome.RESTART:
                pending = self._pending()
                if pending:
                    self._ask(
                        pending,
                        startup=startup,
                        auto_accept=startup,
                        operation_id=result.target.operation_id,
                    )
                    return
                self.notice.emit(
                    "error",
                    self.tr("Update package not found, please try updating again."),
                )
                self.updates.resolve_restart(result.target.operation_id)
        if startup:
            self._bundles()

    def _pending(self):
        try:
            return pending_update()
        except AttemptsExceeded:
            self.notice.emit(
                "warning",
                self.tr(
                    "Update failed too many times, local update package has been cleared."
                ),
            )
        except OSError as exc:
            self.notice.emit("error", str(exc))
        return None

    def install_now(self):
        if self.closed or self.prompt:
            return
        if any(t.source != UpdateSource.CHECK for t in self.updates.active):
            self.notice.emit("warning", self.tr("Update is already running"))
            return
        pending = self._pending()
        if pending:
            self._ask(pending, startup=False, auto_accept=False)
        else:
            self.notice.emit(
                "error", self.tr("Update package not found, please try updating again.")
            )

    def _ask(self, pending, *, startup, auto_accept, operation_id=""):
        key = uuid4().hex
        try:
            timestamp = pending.package.stat().st_mtime_ns
        except OSError as exc:
            self.notice.emit("error", str(exc))
            if operation_id:
                self.updates.resolve_restart(operation_id)
            if startup:
                self._bundles()
            return
        operation_id = operation_id or key
        self.updates.hold_restart(operation_id)
        self.prompt = RestartPrompt(
            key, auto_accept, startup, operation_id, pending.package, timestamp
        )
        self.prompt_requested.emit(self.prompt)

    def answer(self, key, accepted):
        if self.closed or not self.prompt or self.prompt.key != key:
            return
        prompt, self.prompt = self.prompt, None
        if accepted:
            try:
                pending = self._pending()
                if (
                    not pending
                    or pending.package != prompt.package
                    or pending.package.stat().st_mtime_ns != prompt.timestamp
                ):
                    raise ValueError(
                        self.tr(
                            "The pending update package has changed. Please try again."
                        )
                    )
                install_pending(direct=bool(self.intent and self.intent.direct))
            except Exception as exc:  # noqa: BLE001 - leave the package ready to retry
                logger.exception("无法启动更新程序")
                self.notice.emit(
                    "error", self.tr("Failed to start updater: {}").format(str(exc))
                )
            else:
                self.outcome = "restarting"
                self.close()
                self.updates.begin_shutdown()
                self.exit_requested.emit()
                return
        self.updates.resolve_restart(prompt.operation_id)
        if prompt.startup:
            self._bundles()
        elif self._ready and not self.outcome:
            self._finish()

    def _finish(self):
        if self.closed or self.outcome or self.prompt or self.waiting_for:
            return
        intent = self.intent
        config = self.coordinator.configs.get_config(intent.config_id)
        bundle = (
            self.coordinator.configs.get_bundle_info_for_config(config)
            if config
            else None
        )
        if not intent.auto_run:
            self.outcome = "disabled"
        elif not bundle:
            self.outcome = "missing"
        elif Path(bundle["path"]).resolve() in self.updates.unavailable:
            self.outcome = "resource_unavailable"
        else:
            # Reserve before submitting. A nested Qt callback cannot submit again.
            self.outcome = "submitted"
            request = IpcRequest(
                IpcCommand.RUN, {"config_id": intent.config_id, "force_restart": False}
            )
            response = self.dispatcher.submit_startup(request)
            if response.succeeded:
                self.run_accepted.emit()
            else:
                self.outcome = response.code or "rejected"
                self.notice.emit(
                    "warning",
                    self.tr("Could not start {}: {}").format(
                        intent.config_id, self.outcome
                    ),
                )
        logger.info("启动运行 %s: %s", intent.config_id, self.outcome)
        if not intent.application and not self._pending():
            self.updates.application(UpdateSource.CHECK)
        if intent.multi and not intent.bundles:
            for name, directory, interface in self.coordinator.bundle_entries():
                if interface:
                    self.updates.bundle(UpdateSource.CHECK, name, directory, interface)

    def close(self):
        self._closed = True
        self.prompt = None
        if self._initializing and not self._initializing.done():
            self._initializing.cancel()
