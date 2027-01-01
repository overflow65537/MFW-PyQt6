"""One operation per call. No cache, no desktop dependencies and no retained URLs."""

from collections.abc import Callable
from pathlib import Path

from app.core.config.locks import ConfigBusy
from app.core.utils.resource_hash import ResourceLoadError
from app.utils.local_update import Staging, handoff, stage_local

from . import hotfix
from .downloader import download, verify_package
from .models import (
    CdkState,
    CdkStatus,
    DownloadPlan,
    Origin,
    Problem,
    ReleaseInfo,
    Stage,
    UpdateFailure,
    UpdateOutcome,
    UpdateProgress,
    UpdateRequest,
    UpdateResult,
    UpdateSource,
)
from .policy import (
    allow_mirror,
    can_fallback,
    check_origins,
    download_origins,
    is_current,
)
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
        self.cancelled = cancelled
        self.mirror: Mirror | None = None
        self.status = None
        self.recovery: Path | None = None
        self.stage = Stage.CONFIG
        self.origin: Origin | None = None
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
            cdk_status=self.mirror.status if self.mirror else self.status,
            recovery=self.recovery,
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
                    self.mirror = Mirror(self.client)
                    release = self.mirror.check()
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
                self.client.checkpoint()
                if not can_fallback(error.failure):
                    return self.finish(UpdateOutcome.FAILED)
        return self.missing_repository()

    def update(self, progress: Callable[[UpdateProgress], None]) -> UpdateResult:
        target = self.request.target
        self.client.checkpoint()
        if target.source == UpdateSource.DROP:
            return self.local()

        pinned = ""
        for attempt, origin in enumerate(download_origins(self.request), start=1):
            self.client.checkpoint()
            self.origin = origin

            def report(
                stage: Stage,
                received: int = 0,
                total: int = 0,
                *,
                number=attempt,
                source=origin,
            ):
                self.stage = stage
                progress(
                    UpdateProgress(
                        target,
                        active=True,
                        received=received,
                        total=total,
                        attempt=number,
                        origin=source,
                        stage=stage,
                    )
                )

            try:
                report(Stage.RELEASE)
                if origin == Origin.MIRROR:
                    provider = self.mirror = Mirror(self.client)
                    release, data = provider.for_update()
                    # Lock only after a trustworthy response, before checking
                    # URL, package type, checksum, transport or archive contents.
                    pinned = release.version
                else:
                    provider = GitHub(self.client)
                    release, data = provider.for_update(pinned)
                self.client.checkpoint()
                if target.source != UpdateSource.RESET and is_current(
                    target.version, release.version
                ):
                    return self.finish(UpdateOutcome.CURRENT, release)
                report(Stage.PACKAGE)
                plan = provider.plan(release, data)
                return self.transfer(plan, report)
            except UpdateError as error:
                failure = error.failure
                if (
                    self.mirror
                    and origin == Origin.MIRROR
                    and failure.code
                    and failure.stage == Stage.DOWNLOAD
                ):
                    failure = self.mirror.reject(
                        failure.code, failure.http_status, failure.stage
                    ).failure
                self.failures.append(failure)
                self.client.checkpoint()
                if not can_fallback(failure):
                    return self.finish(UpdateOutcome.FAILED)
        return self.missing_repository()

    def transfer(self, plan: DownloadPlan, report: Callable) -> UpdateResult:
        self.client.checkpoint()
        with Staging(self.request.target.operation_id) as staging:
            try:
                report(Stage.DOWNLOAD)
                path = download(
                    self.client,
                    plan,
                    staging.directory,
                    progress=lambda done, total: report(Stage.DOWNLOAD, done, total),
                )
                report(Stage.VERIFY)
                self.client.checkpoint()
                archive = verify_package(plan, path, self.client.checkpoint)
                incoming_paths = None
                if plan.in_place:
                    try:
                        incoming_paths = hotfix.prepare(
                            archive,
                            staging.directory / "staged",
                            self.client.checkpoint,
                        )
                    except ValueError:
                        raise UpdateError(
                            UpdateFailure(
                                plan.release.origin,
                                Stage.VERIFY,
                                Problem.BAD_ARCHIVE,
                            )
                        ) from None
                self.client.checkpoint()
                report(Stage.INSTALL)
                if incoming_paths is not None:
                    hotfix.install(
                        self.request,
                        staging,
                        plan.release.version,
                        self.client.checkpoint,
                        incoming_paths=incoming_paths,
                    )
                    return self.finish(UpdateOutcome.APPLIED, plan.release)
                if not handoff(
                    staging,
                    archive,
                    source=plan.release.origin.value,
                    mode="hotfix" if plan.incremental else "full",
                    version=plan.release.version,
                    cancelled=self.cancelled,
                ):
                    raise Cancelled
                return self.finish(UpdateOutcome.RESTART, plan.release)
            finally:
                self.recovery = staging.recovery

    def local(self) -> UpdateResult:
        self.stage = Stage.INSTALL
        package = self.request.local_package
        if not package:
            raise FileNotFoundError
        with Staging(self.request.target.operation_id) as staging:
            try:
                if not stage_local(staging, package, cancelled=self.cancelled):
                    raise Cancelled
                return self.finish(UpdateOutcome.RESTART)
            finally:
                self.recovery = staging.recovery


def check(
    request: UpdateRequest,
    *,
    get: Callable | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> UpdateResult:
    """Query metadata only, even when a server offers an authenticated download."""
    if request.target.source != UpdateSource.CHECK:
        raise ValueError("Expected a check request")
    operation = _Operation(request, get, cancelled)
    try:
        return operation.check()
    except Cancelled:
        return operation.finish(UpdateOutcome.CANCELLED)


def update(
    request: UpdateRequest,
    *,
    get: Callable | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[UpdateProgress], None] = lambda event: None,
) -> UpdateResult:
    """Start from this request alone. Transfer and install at most one verified package."""
    if request.target.source == UpdateSource.CHECK:
        raise ValueError("Check requests cannot install an update")
    operation = _Operation(request, get, cancelled)
    try:
        return operation.update(progress)
    except Cancelled:
        return operation.finish(UpdateOutcome.CANCELLED)
    except (OSError, ValueError, RuntimeError) as exc:
        problem = Problem.INSTALL
        if isinstance(exc, ConfigBusy):
            problem = Problem.BUSY
        elif isinstance(exc, ResourceLoadError):
            problem = Problem.RESOURCE_LOAD
        elif isinstance(exc, OSError):
            problem = Problem.DISK
        operation.failures.append(
            UpdateFailure(
                operation.origin,
                operation.stage,
                problem,
                errno=getattr(exc, "errno", None),
            )
        )
        return operation.finish(UpdateOutcome.FAILED)
