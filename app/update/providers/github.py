"""GitHub release metadata for one repository, with exact tag lookup on fallback."""

from urllib.parse import quote

from app.update.assets import select_asset
from app.update.models import (
    DownloadPlan,
    Origin,
    Problem,
    ReleaseInfo,
    Stage,
    UpdateFailure,
    UpdateKind,
    UpdateSource,
)
from app.update.transport import (
    HttpClient,
    UpdateError,
    read_json,
    require_success,
    version_name,
)
from hotfix_extract import (
    CFA_SETTING_FILENAME,
    LEGACY_UPDATE_FLAG_FILENAME,
    cfa_setting_update_flag,
    read_cfa_setting,
)


class GitHub:
    def __init__(self, client: HttpClient):
        self.client = client
        self.repository = client.request.query.repository
        self.api = f"https://api.github.com/repos/{self.repository}"

    def check(self) -> ReleaseInfo:
        release, _ = self._release("")
        return release

    def for_update(self, tag: str) -> tuple[ReleaseInfo, dict]:
        return self._release(tag)

    def plan(self, release: ReleaseInfo, data: dict) -> DownloadPlan:
        request = self.client.request
        target = request.target
        bundle = target.kind == UpdateKind.BUNDLE
        tag = quote(release.version, safe="")
        if (bundle and not request.query.multiplatform) or (
            target.kind == UpdateKind.PROJECT
            and target.source != UpdateSource.RESET
            and self._can_hotfix(tag)
        ):
            return DownloadPlan(release, f"{self.api}/zipball/{tag}", in_place=True)

        asset = select_asset(data.get("assets"), request, release.version)
        if not asset:
            raise UpdateError(
                UpdateFailure(
                    Origin.GITHUB,
                    Stage.PACKAGE,
                    Problem.NO_PACKAGE,
                    version=release.version,
                )
            )
        digest = asset.get("digest")
        size = asset.get("size")
        return DownloadPlan(
            release,
            asset["browser_download_url"].strip(),
            in_place=bundle,
            sha256=digest[7:].lower()
            if isinstance(digest, str) and digest.startswith("sha256:")
            else "",
            size=size if type(size) is int and size > 0 else None,
        )

    def _can_hotfix(self, tag: str) -> bool:
        local = cfa_setting_update_flag(
            read_cfa_setting(self.client.request.target.directory)
        )
        if not local:
            return False
        base = f"https://raw.githubusercontent.com/{self.repository}/{tag}"
        for name in (CFA_SETTING_FILENAME, LEGACY_UPDATE_FLAG_FILENAME):
            try:
                with self.client.open(
                    Origin.GITHUB, f"{base}/{name}", stage=Stage.PACKAGE
                ) as response:
                    require_success(response, Origin.GITHUB, Stage.PACKAGE)
                    if name == CFA_SETTING_FILENAME:
                        remote = cfa_setting_update_flag(
                            read_json(response, Origin.GITHUB)
                        )
                    else:
                        remote = response.text.strip()
                    if remote:
                        return remote == local
            except UpdateError:
                continue
        # No confirmed matching flag. Use the full published package.
        return False

    def _release(self, tag: str = "") -> tuple[ReleaseInfo, dict]:
        path = f"tags/{quote(tag, safe='')}" if tag else "latest"
        with self.client.open(Origin.GITHUB, f"{self.api}/releases/{path}") as response:
            require_success(response, Origin.GITHUB, Stage.RELEASE, tag=tag)
            data = read_json(response, Origin.GITHUB)
        version = version_name(data.get("tag_name"), Origin.GITHUB)
        if tag and version != tag:
            raise UpdateError(
                UpdateFailure(
                    Origin.GITHUB,
                    Stage.RELEASE,
                    Problem.TAG_UNAVAILABLE,
                    version=tag,
                )
            )
        note = data.get("body")
        return ReleaseInfo(
            Origin.GITHUB, version, note if isinstance(note, str) else ""
        ), data
