"""Single-run command line host. Intentionally import Core only in 'run'."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
import json
import logging
from pathlib import Path
import signal
import sys

from app.core.config.repository import ConfigLoadError, JsonConfigRepository
from app.core.config.locks import validate_id
from app.core.model import Event, Interaction, Outcome, RunMode, RunResult
from app.utils.console import machine_output, prepare_streams


def _parser():
    parser = argparse.ArgumentParser(prog="MFW --cli", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("config", help="Inspect existing configurations")
    config.add_subparsers(required=True).add_parser("list", help="Print IDs and names")
    run = commands.add_parser(
        "run", help="Run a single configuration", allow_abbrev=False
    )
    run.add_argument("--config", action="append", required=True, metavar="ID")
    run.add_argument("--task", action="append", metavar="ID")
    run.add_argument(
        "--wait",
        action="store_true",
        help="Wait for a key after releasing the configuration",
    )
    return parser


def _exit_code(result: RunResult) -> int:
    if result.ok:
        return 0
    if result.code in {
        "NEEDS_CONFIRMATION",
        "RESOURCE_REJECTED",
        "CONFIRMATION_TIMEOUT",
    }:
        return 3
    if result.code in {
        "CONFIG_BUSY",
        "BUNDLE_BUSY",
        "DEVICE_BUSY",
        "AGENT_IDENTIFIER_BUSY",
    }:
        return 4
    if result.outcome == Outcome.CANCELLED:
        return 130
    if result.code.startswith("INVALID_") or result.code in {
        "DUPLICATE_TASK_ID",
        "INCOMPATIBLE_CONTROLLER",
        "DEVICE_SETUP",
        "RESOURCE_MISSING",
        "RESOURCE_PATH_EMPTY",
        "MISSING_ENTRY",
    }:
        return 2
    return 1


def _encode(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(type(value).__name__)


def _print(out, value):
    print(
        json.dumps(value, default=_encode, ensure_ascii=False, separators=(",", ":")),
        file=out,
        flush=True,
    )


def _interactive():
    return bool(sys.stdin and sys.stdin.isatty() and sys.stderr and sys.stderr.isatty())


async def _confirm(request: Interaction) -> bool | None:
    if not _interactive():
        return None
    identity = json.dumps(request.identity, ensure_ascii=False)
    print(
        f"首次执行资源包 {identity}\n确认信任并运行？[y/N] ",
        file=sys.stderr,
        end="",
        flush=True,
    )
    if sys.platform == "win32":
        import msvcrt

        while not msvcrt.kbhit():
            await asyncio.sleep(0.05)
        answer = msvcrt.getwch()
        print(file=sys.stderr, flush=True)
    else:
        import select

        while not select.select([sys.stdin], [], [], 0)[0]:
            await asyncio.sleep(0.05)
        answer = sys.stdin.readline().strip()
    return answer.lower() in ("y", "yes")


def _wait_for_key():
    print("执行已结束，按任意键退出。", file=sys.stderr, flush=True)
    if sys.platform == "win32":
        import msvcrt

        msvcrt.getwch()
        return
    import termios
    import tty

    fd = sys.stdin.fileno()
    original = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, original)


@contextmanager
def _interrupts(callback):
    if sys.platform == "win32":
        # AttachConsole resets the CRT signal handlers of windowed executables.
        # Register directly with Windows after attachment. The handler runs
        # on a system thread and may only schedule work on the owning loop.
        import win32api

        def handle(kind):
            if kind not in (0, 1):  # CTRL_C_EVENT, CTRL_BREAK_EVENT
                return False
            callback()
            return True

        win32api.SetConsoleCtrlHandler(handle, True)
        try:
            yield
        finally:
            win32api.SetConsoleCtrlHandler(handle, False)
    else:
        previous = signal.signal(signal.SIGINT, lambda *_: callback())
        try:
            yield
        finally:
            signal.signal(signal.SIGINT, previous)


async def _run(root, repo, config_id, mode, out):
    from app.core.core import Core
    from app.core.runner.executors import ExecutionPools

    loop = asyncio.get_running_loop()

    def report(event: Event):
        _print(
            out,
            {
                "type": "event",
                "kind": event.kind,
                "config_id": event.config_id,
                "run_id": event.run_id,
                "seq": event.seq,
                "task_id": event.task_id,
                "data": event.data,
            },
        )

    with ExecutionPools(parallelism=1) as pools:
        core = Core(
            config_id,
            workdir=root,
            pools=pools,
            repo=repo,
            on_event=report,
            interact=_confirm,
        )
        stopping: asyncio.Task[RunResult | None] | None = None

        def stop():
            nonlocal stopping
            if stopping is None:
                stopping = asyncio.create_task(core.stop())

        with _interrupts(lambda: loop.call_soon_threadsafe(stop)):
            try:
                result = await core.run(mode)
            finally:
                await core.close()
                if stopping:
                    await stopping
    return result


def run_cli(root: Path, arguments: list[str]) -> int:
    prepare_streams(attach=True)
    parser = _parser()
    args = parser.parse_args(arguments)
    logging.basicConfig(
        stream=sys.stderr, level=logging.ERROR, format="%(levelname)s %(message)s"
    )
    repo = JsonConfigRepository.at(root)
    with machine_output() as out:
        if args.command == "config":
            try:
                items = [
                    {"config_id": key, "name": repo.get(key).name}
                    for key in repo.list_configs()
                ]
            except (ConfigLoadError, KeyError, TypeError, ValueError, OSError):
                _print(out, {"type": "error", "code": "INVALID_CONFIG"})
                return 2
            _print(out, items)
            return 0
        if len(args.config) != 1 or len(args.task or ()) > 1:
            parser.error("run accepts exactly one configuration and at most one task")
        try:
            key = validate_id(args.config[0])
            mode = RunMode(task_id=args.task[0] if args.task else None)
        except ValueError as exc:
            parser.error(str(exc))
        try:
            result = asyncio.run(_run(root, repo, key, mode, out))
        except KeyboardInterrupt:
            return 130
        except Exception as exc:
            print(f"CLI startup failed ({type(exc).__name__})", file=sys.stderr)
            _print(out, {"type": "error", "code": "STARTUP_FAILED"})
            return 1
        code = _exit_code(result)
        _print(
            out,
            {
                "type": "result",
                "config_id": key,
                "run_id": result.run_id,
                "outcome": result.outcome,
                "code": result.code,
                "detail": result.detail,
                "started": result.started,
                "elapsed": result.elapsed,
                "stop_requested": result.stop_requested,
                "save_errors": result.save_errors,
                "cleanup_errors": result.cleanup_errors,
                "tasks": [asdict(task) for task in result.tasks],
                "exit_code": code,
            },
        )
        if args.wait and result.started and _interactive():
            try:
                _wait_for_key()
            except (KeyboardInterrupt, EOFError, OSError):
                pass
        return code
