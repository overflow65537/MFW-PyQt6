"""Desktop-only startup, resource lifetime and Qt event-loop wiring."""

import asyncio
import faulthandler
import os
import sys
from contextlib import ExitStack, closing
from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from app.common.__version__ import __version__
from app.common.config import cfg, init_language_on_first_run
from app.common.theme_manager import apply_theme_from_config
from app.common.translations import install_translations
from app.utils.logger import logger
from app.utils.single_instance import (
    SingleInstanceGuard,
    is_running_with_admin_privileges,
    launch_as_admin,
)
from app.utils.startup_dialog import StartupDialogManager
from app.utils.startup_strategy import (
    ExistingInstanceAction,
    Recovery,
    decide_existing_instance_action,
    recover_instance,
    reuse_instance,
)
from mfw_cli import parse_startup_cli


def _create_gui(qt_args: list[str]) -> QApplication:
    app = QApplication.instance()
    if app is None:
        scale = cfg.get(cfg.dpiScale)
        if scale != "Auto":
            os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
            os.environ["QT_SCALE_FACTOR"] = str(scale)
        app = QApplication([sys.argv[0], *qt_args])
        app.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)
        apply_theme_from_config()
    if not isinstance(app, QApplication):
        raise RuntimeError("Desktop mode requires a QApplication")
    return app


def _load_runtime(dialogs: StartupDialogManager) -> bool:
    try:
        # Load these modules before importing window code, including in Nuitka.
        from maa.context import Context  # noqa: F401
        from maa.custom_action import CustomAction  # noqa: F401
        from maa.custom_recognition import CustomRecognition  # noqa: F401
        from maa.library import Library

        Library.version()
        return True
    except (ImportError, OSError) as error:
        markers = (
            "dll",
            "vcruntime",
            "msvcp",
            "api-ms-win",
            "找不到指定的模块",
            "specified module could not be found",
            "failed to load",
            "cannot load",
        )
        if sys.platform != "win32" or not any(
            key in str(error).lower() for key in markers
        ):
            raise
        if dialogs.show_vcredist_missing():
            QDesktopServices.openUrl(
                QUrl("https://aka.ms/vs/17/release/vc_redist.x64.exe")
            )
        return False


def _cancel_pending(loop) -> None:
    # A cancellation handler may itself schedule a final coroutine.
    for _ in range(2):
        pending = asyncio.all_tasks(loop)
        if not pending:
            break
        for task in pending:
            task.cancel()
        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))


def _run_window(app, loop, guard, options):
    from app.desktop.app_command_dispatcher import AppCommandDispatcher
    from app.view.main_window.assembly import create_window, dispose_window

    # Native work must drain before dispatcher cancellation and window disposal.
    with ExitStack() as views, ExitStack() as cleanup:
        dispatcher = AppCommandDispatcher(loop)
        cleanup.callback(_cancel_pending, loop)
        cleanup.callback(lambda: loop.run_until_complete(dispatcher.close()))
        if not guard.start_activation_server(app, dispatcher.submit):
            logger.warning("单实例 IPC 服务启动失败，重复启动时将无法控制已有窗口")
        try:
            from app.utils.gpu_cache import gpu_cache

            gpu_cache.initialize()
        except Exception as error:  # noqa: BLE001 - optional cache
            logger.warning("GPU 信息缓存初始化失败，忽略: %s", error)

        window = create_window(loop, dispatcher, options)
        views.callback(dispose_window, window)
        cleanup.callback(lambda: loop.run_until_complete(window.finish_shutdown()))
        window.show()
        app.aboutToQuit.connect(loop.stop)
        cleanup.callback(app.aboutToQuit.disconnect, loop.stop)
        loop.run_forever()


def _run_owner(app, loop, guard, options, dialogs) -> int:
    from app.utils.crypto import crypto_manager

    logger.info("MFW 版本:%s", __version__)
    logger.info("当前工作目录: %s", os.getcwd())

    def report(*error):
        logger.exception("未捕获的全局异常:", exc_info=error)
        try:
            dialogs.show_exception(*error)
        except Exception:  # noqa: BLE001 - avoid recursion in the exception hook
            logger.exception("显示异常弹窗失败")

    def report_async(_loop, context):
        logger.exception("异步任务异常:", exc_info=context.get("exception"))

    with ExitStack() as cleanup:
        Path("debug").mkdir(exist_ok=True)
        stream = cleanup.enter_context(
            Path("debug/crash.log").open("a", encoding="utf-8")
        )
        faulthandler.enable(file=stream, all_threads=True)
        cleanup.callback(faulthandler.disable)
        crypto_manager.ensure_key_exists()
        cleanup.callback(setattr, sys, "excepthook", sys.excepthook)
        sys.excepthook = report
        loop.set_exception_handler(report_async)
        if not _load_runtime(dialogs):
            return 1
        _run_window(app, loop, guard, options)
    return 0


def run_desktop(anchor: Path) -> int:
    options, qt_args, deprecated = parse_startup_cli()
    with closing(SingleInstanceGuard(str(anchor))) as guard:
        action = decide_existing_instance_action(
            existing_instance=not guard.acquire(),
            reuse_existing=options.reuse_existing,
            force_restart=options.force_restart,
        )
        if action == ExistingInstanceAction.REUSE:
            # Keep a strong reference while local IPC is in flight.
            try:
                app = QCoreApplication.instance() or QCoreApplication([sys.argv[0]])
            except Exception:  # noqa: BLE001 - preserve the reuse exit code
                logger.exception("复用已有实例时初始化 Qt 失败")
                return 3
            return reuse_instance(guard, options)

        first = action == ExistingInstanceAction.START
        owner = None if first else guard.owner()
        app = _create_gui(qt_args)
        dialogs = StartupDialogManager()
        if first:
            init_language_on_first_run()
        language = cfg.get(cfg.language)
        install_translations(app, language)
        if deprecated:
            logger.warning("检测到已弃用的启动参数: %s", ", ".join(deprecated))
            dialogs.show_deprecated_cli(deprecated)

        with QEventLoop(app) as loop, ExitStack() as cleanup:
            asyncio.set_event_loop(loop)
            cleanup.callback(asyncio.set_event_loop, None)
            if not first:
                outcome = loop.run_until_complete(
                    recover_instance(guard, owner, action, closing=dialogs.closing)
                )
                if outcome == Recovery.ACTIVATED:
                    return 0
                if outcome == Recovery.CHANGED:
                    logger.warning("恢复期间已有实例发生变化，取消重启")
                    return 1
                if outcome == Recovery.FAILED:
                    admin = is_running_with_admin_privileges()
                    elevate = dialogs.show_stale_instance_recovery_failed(
                        is_admin=admin
                    )
                    if elevate and not admin and guard.owner() == owner:
                        try:
                            launch_as_admin(anchor, sys.argv[1:])
                        except OSError:
                            logger.exception("管理员启动请求失败")
                    return 1
                init_language_on_first_run()
                if cfg.get(cfg.language) != language:
                    install_translations(app, cfg.get(cfg.language))
            return _run_owner(app, loop, guard, options, dialogs)
