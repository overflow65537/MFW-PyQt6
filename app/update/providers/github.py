"""GitHub release metadata for one repository, with exact tag lookup on fallback."""

from urllib.parse import quote

from app.update.models import Origin, Problem, ReleaseInfo, Stage, UpdateFailure
from app.update.transport import (
    HttpClient,
    UpdateError,
    read_json,
    require_success,
    version_name,
)


class GitHub:
    def __init__(self, client: HttpClient):
        self.client = client
        self.repository = client.request.query.repository
        self.api = f"https://api.github.com/repos/{self.repository}"

    def check(self) -> ReleaseInfo:
        release, _ = self._release()
        return release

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
