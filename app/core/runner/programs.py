"""Subprocess policy for explicit pretask and builtin program entries."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import shlex
import subprocess
from threading import Event

from app.core.model import CoreError
from app.core.plan import PreTask
from app.core.utils.option_secret import decrypt_option_tree


def _execute(argv, cwd, stop: Event, *, wait=True, capture=False):
    if stop.is_set():
        raise CoreError("CANCELLED")
    output = subprocess.PIPE if capture else subprocess.DEVNULL
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=output,
        stderr=output,
        close_fds=True,
    )
    if not wait:
        return None, b"", b""
    try:
        while not stop.is_set():
            try:
                stdout, stderr = proc.communicate(timeout=0.2)
                return proc.returncode, stdout or b"", stderr or b""
            except subprocess.TimeoutExpired:
                continue
        raise CoreError("CANCELLED")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


async def run_pretask(
    entry: PreTask, bundle: Path, definitions: dict, stop: Event, emit
):
    executable = bundle / entry.executable.replace("{PROJECT_DIR}", str(bundle))
    args = [arg.replace("{PROJECT_DIR}", str(bundle)) for arg in entry.args]
    if entry.options:
        values = decrypt_option_tree(entry.options, definitions)
        args.append(json.dumps(values, ensure_ascii=False, separators=(",", ":")))
    emit("pretask", index=entry.index)
    try:
        code, out, err = await asyncio.to_thread(
            _execute, [str(executable), *args], bundle, stop, capture=True
        )
    except OSError as exc:
        raise CoreError("PRETASK_START_FAILED", index=entry.index) from exc
    for stream, level in ((out, "INFO"), (err, "WARNING")):
        for line in stream.decode("utf-8", "replace").splitlines():
            if line.strip():
                emit("log", level=level, text=f"[PreTask{entry.index}] {line.strip()}")
    if code != 0:
        raise CoreError("PRETASK_FAILED", index=entry.index, returncode=code)


async def run_program(workdir: Path, stop: Event, path: str, args, wait: bool):
    if isinstance(args, str):
        args = shlex.split(args)
    result, _, _ = await asyncio.to_thread(
        _execute, [path, *(args or [])], workdir, stop, wait=wait
    )
    return result
