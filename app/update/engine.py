"""One operation per call. No cache, no desktop dependencies and no retained URLs."""

from collections.abc import Callable

from .models import (
    CdkState,
    CdkStatus,
    Origin,
    Problem,
    ReleaseInfo,
    Stage,
    UpdateFailure,
    UpdateOutcome,
    UpdateRequest,
    UpdateResult,
    UpdateSource,
)
from .policy import allow_mirror, can_fallback, check_origins, is_current
from .providers.github import GitHub
from .providers.mirror import Mirror
from .transport import Cancelled, HttpClient, UpdateError


class _Operation:
    def __init__(
        self,
        request: UpdateRequest,
        get: Callable | None,
        cancelled: Callable[[], bool],
    ):
        self.request = request
        self.client = HttpClient(request, get=get, cancelled=cancelled)
        self.failures: list[UpdateFailure] = []
        self.status = None
        if request.cdk_unreadable and allow_mirror(request.query):
            self.status = CdkStatus(
                request.query.revision, request.query.rid, CdkState.UNREADABLE
            )

    def finish(
        self, outcome: UpdateOutcome, release: ReleaseInfo | None = None
    ) -> UpdateResult:
        return UpdateResult(
            self.request.target,
            outcome,
            version=release.version if release else "",
            release_note=release.note if release else "",
            origin=release.origin if release else None,
            failures=tuple(self.failures),
            cdk_status=self.status,
        )

    def missing_repository(self) -> UpdateResult:
        missing_both = (
            self.request.target.source != UpdateSource.CHECK
            and allow_mirror(self.request.query)
            and not self.request.cdk
        )
        self.failures.append(
            UpdateFailure(
                Origin.GITHUB,
                Stage.CONFIG,
                Problem.NO_CREDENTIAL_OR_REPOSITORY
                if missing_both
                else Problem.NO_REPOSITORY,
            )
        )
        return self.finish(UpdateOutcome.FAILED)

    def check(self) -> UpdateResult:
        for origin in check_origins(self.request.query):
            self.client.checkpoint()
            try:
                if origin == Origin.MIRROR:
                    mirror = Mirror(self.client)
                    try:
                        release = mirror.check()
                    finally:
                        self.status = mirror.status
                else:
                    release = GitHub(self.client).check()
                self.client.checkpoint()
                outcome = (
                    UpdateOutcome.CURRENT
                    if is_current(self.request.target.version, release.version)
                    else UpdateOutcome.AVAILABLE
                )
                return self.finish(outcome, release)
            except UpdateError as error:
                self.failures.append(error.failure)
                if not can_fallback(error.failure):
                    return self.finish(UpdateOutcome.FAILED)
        return self.missing_repository()


def check(
    request: UpdateRequest,
    *,
    get: Callable | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> UpdateResult:
    """Query metadata only, even when a server offers an authenticated download."""
    operation = _Operation(request, get, cancelled)
    try:
        return operation.check()
    except Cancelled:
        return operation.finish(UpdateOutcome.CANCELLED)
