"""Network error classification shared with the desktop notification adapter."""

import json
from enum import StrEnum

import requests


class NetworkErrorCategory(StrEnum):
    RATE_LIMIT = "rate_limit"
    SSL_ERROR = "ssl_error"
    TIMEOUT = "timeout"
    CONNECTION_ERROR = "connection_error"
    DNS_ERROR = "dns_error"
    HTTP_4XX = "http_4xx"
    HTTP_5XX = "http_5xx"
    RESPONSE_ERROR = "response_error"
    CONFIG_ERROR = "config_error"
    MIRROR_KEY_EXPIRED = "mirror_key_expired"
    MIRROR_KEY_INVALID = "mirror_key_invalid"
    MIRROR_QUOTA_EXHAUSTED = "mirror_quota_exhausted"
    MIRROR_KEY_MISMATCHED = "mirror_key_mismatched"
    MIRROR_KEY_BLOCKED = "mirror_key_blocked"
    MIRROR_TEST_DOWNLOAD = "mirror_test_download"
    MIRROR_RESOURCE_NOT_FOUND = "mirror_resource_not_found"
    MIRROR_INVALID_OS = "mirror_invalid_os"
    MIRROR_INVALID_ARCH = "mirror_invalid_arch"
    MIRROR_INVALID_CHANNEL = "mirror_invalid_channel"
    MIRROR_INVALID_PARAMS = "mirror_invalid_params"
    UNKNOWN = "unknown_network_error"


MIRROR_CODE_TO_CATEGORY: dict[int, NetworkErrorCategory] = {
    1001: NetworkErrorCategory.MIRROR_INVALID_PARAMS,
    7001: NetworkErrorCategory.MIRROR_KEY_EXPIRED,
    7002: NetworkErrorCategory.MIRROR_KEY_INVALID,
    7003: NetworkErrorCategory.MIRROR_QUOTA_EXHAUSTED,
    7004: NetworkErrorCategory.MIRROR_KEY_MISMATCHED,
    7005: NetworkErrorCategory.MIRROR_KEY_BLOCKED,
    8009: NetworkErrorCategory.MIRROR_TEST_DOWNLOAD,
    8001: NetworkErrorCategory.MIRROR_RESOURCE_NOT_FOUND,
    8002: NetworkErrorCategory.MIRROR_INVALID_OS,
    8003: NetworkErrorCategory.MIRROR_INVALID_ARCH,
    8004: NetworkErrorCategory.MIRROR_INVALID_CHANNEL,
}


def classify_request_exception(
    exc: BaseException,
    *,
    response: requests.Response | None = None,
) -> NetworkErrorCategory:
    if isinstance(exc, requests.exceptions.SSLError):
        return NetworkErrorCategory.SSL_ERROR
    if isinstance(exc, requests.exceptions.Timeout):
        return NetworkErrorCategory.TIMEOUT
    if isinstance(exc, requests.exceptions.ConnectionError):
        exc_text = str(exc).lower()
        if "name or service not known" in exc_text or "getaddrinfo" in exc_text:
            return NetworkErrorCategory.DNS_ERROR
        return NetworkErrorCategory.CONNECTION_ERROR
    if isinstance(exc, requests.exceptions.HTTPError):
        status = exc.response.status_code if exc.response is not None else None
        if status == 403:
            return NetworkErrorCategory.RATE_LIMIT
        if status is not None and 400 <= status < 500:
            return NetworkErrorCategory.HTTP_4XX
        if status is not None and 500 <= status < 600:
            return NetworkErrorCategory.HTTP_5XX
        return NetworkErrorCategory.HTTP_4XX
    if response is not None:
        status = response.status_code
        if status == 403:
            return NetworkErrorCategory.RATE_LIMIT
        if 400 <= status < 500:
            return NetworkErrorCategory.HTTP_4XX
        if 500 <= status < 600:
            return NetworkErrorCategory.HTTP_5XX
    if isinstance(exc, (json.JSONDecodeError, ValueError, KeyError)):
        return NetworkErrorCategory.RESPONSE_ERROR
    return NetworkErrorCategory.UNKNOWN
