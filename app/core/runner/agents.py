"""Maa AgentClient ownership. Ordinary and embedded agents differ only at launch."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import gettempdir
import threading
import time
from typing import Callable, cast

from maa.agent_client import AgentClient
from maa.library import Library

from app.common.__version__ import __version__
from app.core.config.locks import ConfigBusy, execution_lock
from app.core.model import CoreError
from app.core.plan import DeviceSpec
from app.utils.install_paths import is_packed, resolve_install_anchor

if sys.platform == "win32":
    import pywintypes
    import win32api
    import win32con
    import win32job
    import win32event

logger = logging.getLogger(__name__)


def agent_environment(
    device: DeviceSpec, version: str, language: str
) -> dict[str, str]:
    def encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    return {
        "PI_INTERFACE_VERSION": "v2.12.0",
        "PI_CLIENT_NAME": "MFW",
        "PI_CLIENT_VERSION": __version__,
        "PI_CLIENT_LANGUAGE": language,
        "PI_CLIENT_MAAFW_VERSION": Library.version() or "",
        "PI_VERSION": version,
        "PI_CONTROLLER": encode(device.controller),
        "PI_RESOURCE": encode(device.resource),
    }


def resolve_agent_executable(child_exec: str, project_dir: Path) -> str:
    raw = child_exec.strip()
    if not any(s in raw for s in ("/", "\\", "{PROJECT_DIR}")) and not raw.startswith(
        "."
    ):
        return raw
    path = (project_dir / raw.replace("{PROJECT_DIR}", str(project_dir))).resolve()
    if sys.platform == "win32" and not path.suffix and not path.is_file():
        if path.with_suffix(".exe").is_file():
            return str(path.with_suffix(".exe"))
    return str(path)


def worker_launcher() -> list[str]:
    if is_packed():
        return [str(resolve_install_anchor().resolve(strict=True))]
    main = Path(__file__).resolve().parents[3] / "main.py"
    return [sys.executable, str(main.resolve(strict=True))]


def agent_command(
    entry: dict, bundle: Path, identifier: str, override: bool | None
) -> list[str]:
    child = str(entry.get("child_exec") or "").strip()
    raw = entry.get("child_args", [])
    if not isinstance(raw, list):
        raise CoreError("INVALID_AGENT_ARGS")
    args = [str(a).replace("{PROJECT_DIR}", str(bundle)) for a in raw]
    embedded = entry.get("embedded", False) if override is None else override
    if not embedded:
        if not child:
            raise CoreError("AGENT_CHILD_EXEC_MISSING")
        return [resolve_agent_executable(child, bundle), *args, identifier]

    # A standalone MFW binary cannot interpret arbitrary Python command line flags.
    if child.lower().endswith(".py"):
        args.insert(0, child.replace("{PROJECT_DIR}", str(bundle)))
    while args and args[0] in ("-u", "-B"):
        args.pop(0)
    if args and args[0].startswith("-"):
        raise CoreError(
            "UNSUPPORTED_AGENT_FLAGS", "Use an ordinary Agent for interpreter options"
        )
    script = (
        args.pop(0) if args and args[0].lower().endswith(".py") else "agent/main.py"
    )
    path = (bundle / script).resolve()
    if not path.is_file():
        raise CoreError("AGENT_ENTRY_MISSING", str(path))
    return [*worker_launcher(), "--agent-worker", str(path), *args, identifier]


def timeout_ms(entry: dict, controller_timeout: int | None) -> int | None:
    for raw in (controller_timeout, entry.get("timeout")):
        if raw is None:
            continue
        try:
            seconds = int(raw)
        except (TypeError, ValueError):
            continue
        if seconds < 0:
            return None
        if seconds:
            return seconds * 1000
    return 30_000


def _windows_job():
    """Close-on-host-exit for Agent processes, including venv launchers."""
    if sys.platform != "win32":
        return None
    # pywin32 returns an owning PyHANDLE. Its stubs use None for creation
    # and int for the job APIs. Keep the handle object alive across both calls.
    job = cast(int, win32job.CreateJobObject(None, ""))
    kind = win32job.JobObjectExtendedLimitInformation
    info = win32job.QueryInformationJobObject(job, kind)
    info["BasicLimitInformation"]["LimitFlags"] |= (
        win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    )
    win32job.SetInformationJobObject(job, kind, info)
    return cast(pywintypes.HANDLEType, job)


def _attach(job, proc):
    if job is None:
        return None
    try:
        process = win32api.OpenProcess(
            win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, proc.pid
        )
        try:
            win32job.AssignProcessToJobObject(job, process)
        finally:
            cast(pywintypes.HANDLEType, process).Close()
        return job
    except win32api.error:
        # Some parent jobs disallow nested assignments. Keep the normal
        # disconnect path and the embedded worker's owner watchdog.
        job.Close()
        logger.warning("Could not assign Agent %d to a Windows Job", proc.pid)
        return None


def _close_job(job):
    # A Windows venv can have a launcher, interpreter and console host.
    # Waiting on the launcher or querying ActiveProcesses alone is insufficient.
    with ExitStack() as handles:
        handles.callback(job.Close)
        pids = win32job.QueryInformationJobObject(
            job, win32job.JobObjectBasicProcessIdList
        )
        if not pids:
            return
        processes = []
        for pid in pids:
            try:
                handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
            except win32api.error:
                continue  # already exited
            handles.callback(cast(pywintypes.HANDLEType, handle).Close)
            processes.append(handle)
        win32job.TerminateJobObject(job, 1)
        deadline = time.monotonic() + 3
        for handle in processes:
            remaining = max(0, int((deadline - time.monotonic()) * 1000))
            if (
                win32event.WaitForSingleObject(handle, remaining)
                != win32event.WAIT_OBJECT_0
            ):
                raise CoreError("AGENT_RELEASE_FAILED")


@dataclass
class _Child:
    index: int
    client: AgentClient
    process: subprocess.Popen
    reader: threading.Thread
    job: object | None = None


class AgentGroup:
    """Own all the clients, processes and readers of a single run."""

    def __init__(self, emit: Callable[[dict], None]):
        self.emit = emit
        self._children: list[_Child] = []
        self._identifiers = ExitStack()
        self._generation = object()

    def _read(self, index: int, process: subprocess.Popen, generation: object) -> None:
        assert process.stdout is not None  # Spawned with stdout=PIPE.
        with process.stdout as output:
            for line in output:
                if generation is not self._generation:
                    break
                self.emit({"name": "agent", "index": index, "details": line.rstrip()})

    @staticmethod
    def _connect(child: _Child, timeout: int | None, cancelled: threading.Event):
        """Wait for the transport before entering the native blocking RPC.

        A server that exits while importing its script never opens the socket.
        Calling connect() immediately could strand an unlimited-timeout run.
        """
        client, proc, index = child.client, child.process, child.index
        deadline = time.monotonic() + timeout / 1000 if timeout is not None else None
        while not client.alive:
            if cancelled.is_set():
                raise CoreError("CANCELLED")
            if proc.poll() is not None:
                raise CoreError(
                    "AGENT_EXITED",
                    f"Agent {index}",
                    index=index,
                    returncode=proc.returncode,
                )
            if deadline is not None and time.monotonic() >= deadline:
                raise CoreError(
                    "AGENT_CONNECTION_FAILED",
                    f"Agent {index}",
                    timeout_ms=timeout,
                    index=index,
                )
            cancelled.wait(0.05)
        if cancelled.is_set():
            raise CoreError("CANCELLED")
        # Bound the handshake even if a peer disappears just after connecting.
        # Restore the user's timeout for action/recognition RPCs after startup.
        if not client.set_timeout(timeout or 30_000):
            raise CoreError("AGENT_TIMEOUT_UNAVAILABLE")
        connected = client.connect() and client.connected
        if cancelled.is_set():
            raise CoreError("CANCELLED")
        if not connected or proc.poll() is not None:
            code = (
                "AGENT_EXITED" if proc.poll() is not None else "AGENT_CONNECTION_FAILED"
            )
            raise CoreError(
                code,
                f"Agent {index}",
                timeout_ms=timeout,
                index=index,
                returncode=proc.returncode,
            )
        if timeout is None and not client.set_timeout(-1):
            raise CoreError("AGENT_TIMEOUT_UNAVAILABLE")

    def _client(self, entry: dict) -> AgentClient:
        identifier = str(entry.get("identifier") or "").strip()
        if not identifier:
            return AgentClient()
        # Reserve explicit identifiers across workspaces before binding an endpoint.
        key = hashlib.sha256(identifier.encode()).hexdigest()
        try:
            self._identifiers.enter_context(
                execution_lock(Path(gettempdir()) / "mfw-agents", key)
            )
        except ConfigBusy as exc:
            raise CoreError("AGENT_IDENTIFIER_BUSY") from exc
        return AgentClient(identifier)

    def start(
        self,
        entries,
        device: DeviceSpec,
        environment: dict,
        resource,
        controller,
        tasker,
        cancelled: threading.Event,
    ) -> None:
        try:
            for i, entry in enumerate(entries):
                if cancelled.is_set():
                    raise CoreError("CANCELLED")
                client = self._client(entry)
                identifier = client.identifier
                if not identifier:
                    raise CoreError("INVALID_AGENT_IDENTIFIER")
                command = agent_command(
                    entry,
                    device.bundle,
                    identifier,
                    device.settings.get("agent_embedded"),
                )
                env = {**os.environ, **environment}
                if "--agent-worker" in command[:3]:
                    env.update(
                        MFW_WORKER_HOST_PID=str(os.getpid()),
                        PYTHONUTF8="1",
                        PYTHONDONTWRITEBYTECODE="1",
                        PYTHONUNBUFFERED="1",
                    )
                ms = timeout_ms(entry, device.settings.get("agent_timeout"))
                job = _windows_job()
                try:
                    proc = subprocess.Popen(
                        command,
                        cwd=device.bundle,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        close_fds=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                except OSError as exc:
                    if job is not None:
                        job.Close()
                    raise CoreError(
                        "AGENT_START_FAILED", f"Agent {i}: {exc.strerror}"
                    ) from exc
                job = _attach(job, proc)
                reader = threading.Thread(
                    target=self._read,
                    args=(i, proc, self._generation),
                    name=f"agent-{proc.pid}",
                    daemon=True,
                )
                child = _Child(i, client, proc, reader, job)
                self._children.append(child)
                reader.start()
                # From the first native registration the client must be owned
                # by close(), including failed binds and failed handshakes.
                if not client.register_sink(
                    resource, controller, tasker
                ) or not client.bind(resource):
                    raise CoreError("AGENT_BIND_FAILED", f"Agent {i}")
                self._connect(child, ms, cancelled)
            self.check()
        except BaseException:
            self.close()
            raise

    def check(self) -> None:
        for child in self._children:
            if child.process.poll() is not None or not child.client.connected:
                raise CoreError("AGENT_EXITED", f"Agent {child.index}")

    def _close_one(self, child: _Child):
        proc, client = child.process, child.client
        # Run each fallback even if disconnect or Windows Job cleanup fails.
        with ExitStack() as cleanup:
            cleanup.callback(self._finish_reader, child)
            cleanup.callback(self._reap_process, proc)
            if child.job is not None:
                cleanup.callback(_close_job, child.job)
            try:
                connected = client.connected
                client.set_timeout(1_000)
            finally:
                # Even a failed handshake can own sinks on the bound Tasker.
                disconnected = client.disconnect()
            if connected and disconnected and proc.poll() is None:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass

    @staticmethod
    def _reap_process(proc: subprocess.Popen):
        if proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)

    def _finish_reader(self, child: _Child):
        proc = child.process
        if child.reader.ident is not None:
            child.reader.join(timeout=3)
            if child.reader.is_alive():
                raise CoreError("AGENT_RELEASE_FAILED")
        elif proc.stdout:
            proc.stdout.close()
        self.emit(
            {"name": "agent_exit", "index": child.index, "returncode": proc.returncode}
        )

    def close(self) -> None:
        errors = []
        try:
            while self._children:
                child = self._children.pop()
                try:
                    self._close_one(child)
                except Exception as exc:
                    logger.exception("Releasing Agent %d", child.index)
                    errors.append(exc)
        finally:
            self._generation = object()
            self._identifiers.close()
        if errors:
            raise CoreError("AGENT_RELEASE_FAILED") from errors[0]
