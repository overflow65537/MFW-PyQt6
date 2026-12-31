"""Join CLI startup, the window and the single-instance command queue."""

from PySide6.QtCore import QCoreApplication, QEvent

from app.ipc.protocol import IpcCommand, IpcRequest
from app.view.main_window.main_window import MainWindow


def create_window(loop, dispatcher, options):
    if options.config_id:
        dispatcher.submit_startup(
            IpcRequest(IpcCommand.SWITCH_CONFIG, {"config_id": options.config_id})
        )
    window = MainWindow(
        loop=loop,
        dispatcher=dispatcher,
        force_enable_test=options.enable_dev,
    )
    dispatcher.attach_window(window)
    window.startup.schedule(
        loop, direct=options.direct_run, config_id=options.config_id
    )
    return window


def dispose_window(window):
    """Release the widget tree after the event loop has drained, while Qt is alive."""
    window.hide()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
