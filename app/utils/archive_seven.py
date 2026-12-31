#   This file is part of MFW-ChainFlow Assistant.
#
#   SPDX-License-Identifier: AGPL-3.0-or-later

"""Read 7-Zip payloads, including a Windows SFX stub, without executing them."""

import struct
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

_MAGIC = b"7z\xbc\xaf\x27\x1c"
# Match the external updater's 7-Zip reader. Do not scan an entire executable.
_SEARCH_LIMIT = 1024 * 1024


def _offset(path: Path) -> int:
    with path.open("rb") as stream:
        prefix = stream.read(32)
        if prefix.startswith(b"MZ"):
            prefix += stream.read(_SEARCH_LIMIT)
    offset = prefix.find(_MAGIC)
    while 0 <= offset <= len(prefix) - 32:
        # A stub can itself contain signature literals. Check the start header.
        crc, start, size = struct.unpack_from("<IQQ", prefix, offset + 8)
        if (
            crc == zlib.crc32(prefix[offset + 12 : offset + 32])
            and offset + 32 + start + size <= path.stat().st_size
        ):
            return offset
        offset = prefix.find(_MAGIC, offset + 1)
    raise ValueError("Invalid 7-Zip header")


def path_readable_by_py7zr(path: Path | str) -> bool:
    """Cheap drag-over probe. The staged copy is fully tested before publication."""
    try:
        _offset(Path(path))
        return True
    except (OSError, ValueError):
        return False


@contextmanager
def seven_payload(path: Path, checkpoint: Callable[[], None]) -> Iterator[Path]:
    offset = _offset(path)
    if not offset:
        yield path
        return
    # py7zr seeks relative to the start of a file and can reopen it by name.
    # Validate the embedded payload before normalizing the private staging copy.
    with TemporaryDirectory(dir=path.parent) as tmp:
        payload = Path(tmp) / "payload.7z"
        with path.open("rb") as src, payload.open("xb") as dest:
            src.seek(offset)
            while chunk := src.read(1024 * 1024):
                checkpoint()
                dest.write(chunk)
        yield payload
