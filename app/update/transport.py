"""A cancellable HTTP boundary. Transport exceptions and response bodies stay here."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager

import requests

from app.utils.network_errors import NetworkErrorCategory, classify_request_exception

from .models import Origin, Problem, Stage, UpdateFailure, UpdateRequest


class UpdateError(Exception):
    def __init__(self, failure: UpdateFailure):
        self.failure = failure
        super().__init__(failure.problem.value)


class Cancelled(Exception):
    pass


class HttpClient:
    def __init__(
        self,
        request: UpdateRequest,
        *,
        get: Callable | None = None,
        cancelled: Callable[[], bool] = lambda: False,
    ):
        self.request = request
        self._get = get or requests.get
        self._cancelled = cancelled

    def checkpoint(self) -> None:
        if self._cancelled():
            raise Cancelled

    @contextmanager
    def open(
        self,
        origin: Origin,
        url: str,
        *,
        stage: Stage = Stage.RELEASE,
        params: dict | None = None,
    ) -> Iterator[requests.Response]:
        self.checkpoint()
        stream = stage == Stage.DOWNLOAD
        proxies: dict[str, str] | None = None
        headers = {"Accept-Encoding": "identity"} if stream else {}
        if origin == Origin.GITHUB:
            if self.request.proxy:
                proxies = {"http": self.request.proxy, "https": self.request.proxy}
            if self.request.token and url.startswith("https://api.github.com/"):
                headers["Authorization"] = f"token {self.request.token}"
        try:
            # No redirects on the Mirror metadata endpoint carrying the CDK.
            with self._get(
                url,
                params=params,
                headers=headers,
                proxies=proxies,
                stream=stream,
                timeout=(8, 30 if stream else 15),
                verify=self.request.verify_ssl,
                allow_redirects=stream or origin == Origin.GITHUB,
            ) as response:
                self.checkpoint()
                yield response
        except requests.RequestException as exc:
            self.checkpoint()
            raise UpdateError(
                UpdateFailure(
                    origin,
                    stage,
                    Problem.NETWORK,
                    category=classify_request_exception(exc),
                )
            ) from None


def require_success(
    response: requests.Response, origin: Origin, stage: Stage, *, tag: str = ""
) -> None:
    status = response.status_code
    if 200 <= status < 300:
        return
    if origin == Origin.GITHUB and status in {403, 429}:
        category = NetworkErrorCategory.RATE_LIMIT
    elif status >= 500:
        category = NetworkErrorCategory.HTTP_5XX
    else:
        category = NetworkErrorCategory.HTTP_4XX
    problem = Problem.TAG_UNAVAILABLE if tag and status == 404 else Problem.NETWORK
    raise UpdateError(
        UpdateFailure(origin, stage, problem, category, status, version=tag)
    )


def invalid_response(origin: Origin) -> UpdateError:
    return UpdateError(
        UpdateFailure(
            origin,
            Stage.RELEASE,
            Problem.BAD_RESPONSE,
            NetworkErrorCategory.RESPONSE_ERROR,
        )
    )


def read_json(response: requests.Response, origin: Origin) -> dict:
    try:
        value = response.json()
    except ValueError:
        raise invalid_response(origin) from None
    if not isinstance(value, dict):
        raise invalid_response(origin)
    return value


def version_name(value, origin: Origin) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 255:
        raise invalid_response(origin)
    value = value.strip()
    if any(c.isspace() or c in "?#:\\\0" for c in value) or any(
        part in {"", ".", ".."} for part in value.split("/")
    ):
        raise invalid_response(origin)
    return value
