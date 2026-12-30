"""Join CLI startup, the window and the single-instance command queue."""

from app.ipc.protocol import IpcCommand, IpcRequest
from app.view.main_window.main_window import MainWindow


def create_window(loop, dispatcher, options):
    def submit_startup(config_id):
        return dispatcher.submit_startup(
            IpcRequest(IpcCommand.RUN, {"config_id": config_id, "force_restart": False})
        )

    if options.config_id:
        dispatcher.submit_startup(
            IpcRequest(IpcCommand.SWITCH_CONFIG, {"config_id": options.config_id})
        )
    window = MainWindow(
        loop=loop,
        auto_run=options.direct_run,
        startup_config_id=options.config_id,
        force_enable_test=options.enable_dev,
        startup_command_submitter=submit_startup,
        stop_commands=dispatcher.begin_shutdown,
    )
    dispatcher.attach_window(window)
    return window
