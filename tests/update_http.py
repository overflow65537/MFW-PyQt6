"""Offline update tests use prepared requests, including the encoded query string."""

import hashlib
import json
from collections import deque
from io import BytesIO
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import requests


def package(**files):
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, data in (files or {"MFW.exe": b"demo"}).items():
            archive.writestr(name, data)
    return stream.getvalue()


def require_pending_update():
    from app.utils.local_update import pending_update

    pending = pending_update()
    assert pending is not None
    return pending


def mirror(version: object = "v2", code=0, content=None, **fields):
    if content is not None:
        fields.setdefault("url", "https://cdn.invalid/mirror.zip")
        fields.setdefault("update_type", "full")
        fields.setdefault("sha256", hashlib.sha256(content).hexdigest())
        fields.setdefault("filesize", len(content))
    return {
        "code": code,
        "data": {"version_name": version, "release_note": "mirror", **fields},
    }


def github(version="v2", *assets):
    return {
        "tag_name": version,
        "body": "github",
        "assets": [
            {
                "name": name,
                "browser_download_url": f"https://github.com/test/demo/releases/download/{version}/{name}",
            }
            for name in assets
        ],
    }


def response(data, status=200):
    if isinstance(data, (requests.Response, Exception)):
        return data
    result = requests.Response()
    result.status_code = status
    if isinstance(data, bytes):
        result._content = data
    else:
        result._content = json.dumps(data).encode()
        result.headers["Content-Type"] = "application/json"
    result._content_consumed = True
    result.headers["Content-Length"] = str(len(result.content))
    return result


class OfflineHttp:
    """Never fall through to a real network request, including on unexpected calls."""

    def __init__(self, monkeypatch):
        self.replies = deque()
        self.calls = []

        def send(_, request, **options):
            parsed = urlsplit(request.url)
            params = parse_qs(parsed.query, keep_blank_values=True)
            self.calls.append(
                (parsed.netloc, parsed.path, params, request.headers, options)
            )
            if not self.replies:
                raise AssertionError(f"Unexpected request #{len(self.calls)}")
            reply = self.replies.popleft()
            if callable(reply):
                reply = reply()
            reply = response(reply)
            if isinstance(reply, Exception):
                raise reply
            reply.request = request
            reply.url = request.url
            return reply

        monkeypatch.setattr(requests.Session, "send", send)

    @property
    def hosts(self):
        return [call[0] for call in self.calls]

    @property
    def paths(self):
        return [call[1] for call in self.calls]
