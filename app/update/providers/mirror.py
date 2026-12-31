"""MirrorChyan metadata. CDK rejection takes precedence over attached version data."""

from dataclasses import replace
from urllib.parse import quote

from app.update.models import (
    CdkState,
    CdkStatus,
    Origin,
    Problem,
    ReleaseInfo,
    Stage,
    UpdateFailure,
)
from app.update.transport import (
    HttpClient,
    UpdateError,
    invalid_response,
    read_json,
    require_success,
    version_name,
)
from app.utils.network_errors import MIRROR_CODE_TO_CATEGORY, NetworkErrorCategory

_CDK_STATES = {
    7001: CdkState.EXPIRED,
    7002: CdkState.INVALID,
    7003: CdkState.QUOTA,
    7004: CdkState.MISMATCH,
    7005: CdkState.BLOCKED,
}


class Mirror:
    def __init__(self, client: HttpClient):
        self.client = client
        request = client.request
        state = CdkState.UNKNOWN if request.cdk else CdkState.UNSET
        if request.cdk_unreadable:
            state = CdkState.UNREADABLE
        self.status = CdkStatus(request.query.revision, request.query.rid, state)

    def check(self) -> ReleaseInfo:
        release, _ = self._latest(self.client.request.target.version)
        return release

    def reject(self, code: int, http_status: int, stage: Stage) -> UpdateError:
        if self.client.request.cdk and code in _CDK_STATES:
            self.status = replace(
                self.status, state=_CDK_STATES[code], code=code, expires=None
            )
        return UpdateError(
            UpdateFailure(
                Origin.MIRROR,
                stage,
                Problem.NETWORK,
                MIRROR_CODE_TO_CATEGORY.get(code, NetworkErrorCategory.UNKNOWN),
                http_status,
                code,
            )
        )

    def _latest(self, current: str) -> tuple[ReleaseInfo, dict]:
        request = self.client.request
        query = request.query
        rid = quote(query.rid, safe="")
        params = {
            "current_version": current,
            "cdk": request.cdk,
            "os": query.os,
            "arch": query.arch,
            "channel": query.channel,
            "user_agent": "MFW_PyQt6",
        }
        with self.client.open(
            Origin.MIRROR,
            f"https://mirrorchyan.com/api/resources/{rid}/latest",
            params=params,
        ) as response:
            # The API returns a business code and sometimes data even on HTTP 403.
            try:
                payload = read_json(response, Origin.MIRROR)
            except UpdateError:
                require_success(response, Origin.MIRROR, Stage.RELEASE)
                raise
            code = payload.get("code")
            if type(code) is int and code != 0:
                raise self.reject(code, response.status_code, Stage.RELEASE)
            require_success(response, Origin.MIRROR, Stage.RELEASE)
            data = payload.get("data")
            if type(code) is not int or not isinstance(data, dict):
                raise invalid_response(Origin.MIRROR)
            version = version_name(data.get("version_name"), Origin.MIRROR)
            if request.cdk:
                expiry = data.get("cdk_expired_time")
                if type(expiry) is not int or not 0 < expiry <= 253402300799:
                    expiry = None
                if expiry or (isinstance(data.get("url"), str) and data["url"].strip()):
                    self.status = replace(
                        self.status, state=CdkState.VALID, code=0, expires=expiry
                    )
            note = data.get("release_note")
            return ReleaseInfo(
                Origin.MIRROR, version, note if isinstance(note, str) else ""
            ), data
