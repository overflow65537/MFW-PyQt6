"""Subprocess policy for explicit pretask and builtin program entries."""

from __future__ import annotations

import asyncio
import json
import shlex
import shutil
import subprocess
from contextlib import ExitStack, suppress
from pathlib import Path
from tempfile import TemporaryFile
from threading import Event

import psutil

from app.core.model import CoreError
from app.core.plan import PreTask
from app.core.utils.option_secret import (
    PASSWORD_MASK,
    decrypt_option_tree,
    password_field_names,
)
from app.core.utils.option_values import switch_key


def _stop_program(proc: subprocess.Popen):
    # Only a program we're still waiting for belongs to this cancellation.
    children = []
    with suppress(psutil.Error):
        children = psutil.Process(proc.pid).children(recursive=True)
    proc.kill()
    for child in reversed(children):
        with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            child.kill()
    proc.wait(timeout=3)


def _execute(argv, cwd, stop: Event, *, wait=True, capture=False):
    if stop.is_set():
        raise CoreError("CANCELLED")
    with ExitStack() as stack:
        # A launcher can leave descendants holding its stdout handles. Waiting on
        # the direct child and reading files avoids an unbounded wait for pipe EOF.
        out = stack.enter_context(TemporaryFile()) if capture else None
        err = stack.enter_context(TemporaryFile()) if capture else None
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=out if out is not None else subprocess.DEVNULL,
            stderr=err if err is not None else subprocess.DEVNULL,
            close_fds=True,
        )
        if not wait:
            return None, b"", b""
        try:
            while not stop.is_set():
                try:
                    code = proc.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    continue
                if out is None or err is None:
                    return code, b"", b""
                out.seek(0)
                err.seek(0)
                return code, out.read(), err.read()
            raise CoreError("CANCELLED")
        finally:
            if proc.poll() is None:
                _stop_program(proc)


def _option_values(options: dict, definitions: dict) -> dict:
    """Convert the resolved editor tree to PI OptionValue, including active children."""
    values = {}
    for name, entry in options.items():
        definition = definitions[name]
        kind = str(definition.get("type", "select")).lower()
        value = entry.get("value", entry) if isinstance(entry, dict) else entry
        if kind == "switch":
            value = next(
                (
                    case["name"]
                    for case in definition["cases"]
                    if switch_key(case["name"]) == switch_key(value)
                ),
                value,
            )
        elif kind == "input" and isinstance(value, dict):
            value = {k: str(v) for k, v in value.items()}
        values[name] = value
        if isinstance(entry, dict):
            for group in entry.get("branches", {}).values():
                values.update(_option_values(group, definitions))
    return values


def _redactions(values: dict, definitions: dict, payload: str) -> list[str]:
    """A child may echo the full argument, a single field or re-encoded JSON."""
    private = {payload}
    for name, fields in values.items():
        if not isinstance(fields, dict):
            continue
        for key in password_field_names(definitions.get(name)):
            if secret := fields.get(key):
                private.add(secret)
                private.add(json.dumps(secret, ensure_ascii=False)[1:-1])
                private.add(json.dumps(secret)[1:-1])
    return sorted(private, key=len, reverse=True)


async def run_pretask(
    entry: PreTask, bundle: Path, definitions: dict, stop: Event, emit
):
    command = entry.executable.replace("{PROJECT_DIR}", str(bundle))
    executable = bundle / command
    if Path(command).name == command and not executable.is_file():
        executable = shutil.which(command) or executable
    args = [arg.replace("{PROJECT_DIR}", str(bundle)) for arg in entry.args]
    private = []
    if entry.options is not None:
        values = _option_values(
            decrypt_option_tree(entry.options, definitions), definitions
        )
        payload = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
        args.append(payload)
        private = _redactions(values, definitions, payload)
    emit("pretask", index=entry.index)
    try:
        code, out, err = await asyncio.to_thread(
            _execute, [str(executable), *args], bundle, stop, capture=True
        )
    except OSError as exc:
        raise CoreError("PRETASK_START_FAILED", index=entry.index) from exc
    for stream, level in ((out, "INFO"), (err, "WARNING")):
        text = stream.decode("utf-8", "replace")
        for token in private:
            text = text.replace(token, PASSWORD_MASK)
        for line in text.splitlines():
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
