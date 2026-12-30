"""Internal entry point. Import neither Core nor the desktop in a worker."""

from __future__ import annotations

import os
from pathlib import Path
import runpy
import sys
import threading


def _watch_owner(pid: int) -> None:
    """Do not leave an AgentServer running when its host crashes."""
    import psutil

    try:
        parent = psutil.Process(pid)
        # Windows venv launchers and onefile bootstrappers can be between
        # the worker interpreter and its actual owner.
        if os.getppid() != pid and parent not in psutil.Process().parents():
            os._exit(1)
        parent.wait()
    except psutil.NoSuchProcess:
        pass
    except psutil.Error:
        # The OS may deny a process handle. Still notice reparenting or exit.
        import time

        while psutil.pid_exists(pid):
            time.sleep(1)
    os._exit(1)


def run_worker(args: list[str]) -> int:
    from app.utils.console import prepare_streams

    prepare_streams(attach=False)
    if len(args) < 2:
        raise ValueError("An Agent entry and IPC identifier are required")
    entry = Path(args[0]).resolve(strict=True)
    pid = os.environ.pop("MFW_WORKER_HOST_PID", "")
    if pid:
        threading.Thread(target=_watch_owner, args=(int(pid),), daemon=True).start()
    sys.path.insert(0, str(entry.parent))
    sys.argv = [str(entry), *args[1:]]
    sys.dont_write_bytecode = True
    try:
        runpy.run_path(str(entry), run_name="__main__")
    except ModuleNotFoundError as exc:
        print(f"Agent {entry}: missing module {exc.name}", file=sys.stderr)
        return 1
    except ImportError as exc:
        print(
            f"Agent {entry}: import failed ({exc.name}). Check dependencies and "
            "restore the original Agent scripts if previously modified.",
            file=sys.stderr,
        )
        return 1
    return 0
