"""Render safe, structured update errors only after an operation is settled."""

import os
from dataclasses import replace

from PySide6.QtCore import QCoreApplication

from app.update.models import (
    Origin,
    Problem,
    Stage,
    UpdateFailure,
    UpdateOutcome,
    UpdateResult,
)
from app.utils.network_error_helper import update_network_message


def _failure_message(error: UpdateFailure) -> str:
    if error.problem == Problem.NO_REPOSITORY:
        return QCoreApplication.translate(
            "Update", "No valid GitHub repository is configured."
        )
    if error.problem == Problem.NO_CREDENTIAL_OR_REPOSITORY:
        return QCoreApplication.translate(
            "Update",
            "Configure a MirrorChyan CDK or a GitHub repository to download updates.",
        )
    if error.problem == Problem.TAG_UNAVAILABLE:
        return QCoreApplication.translate(
            "Update", "GitHub does not have release {version}."
        ).format(version=error.version)
    if error.problem == Problem.NO_PACKAGE:
        return QCoreApplication.translate(
            "Update", "No compatible package for {version} on {source}."
        ).format(
            version=error.version,
            source="MirrorChyan" if error.origin == "mirror" else "GitHub",
        )
    if error.problem == Problem.BAD_ARCHIVE:
        return QCoreApplication.translate(
            "Update", "The downloaded package is damaged or incomplete."
        )
    if error.problem == Problem.CHECKSUM:
        return QCoreApplication.translate(
            "Update", "The package checksum is missing or does not match."
        )
    if error.problem == Problem.BUSY:
        return QCoreApplication.translate(
            "Update",
            "Resource bundle is in use. Stop tasks and previews before updating.",
        )
    if error.problem == Problem.RESOURCE_LOAD:
        return QCoreApplication.translate(
            "CallbackLogProcessor", "Resource Loading Failed"
        )
    if error.problem == Problem.DISK:
        return QCoreApplication.translate(
            "Update", "Could not read or write update files. {error}"
        ).format(
            error=os.strerror(error.errno) if error.errno else "",
        )
    if error.category and error.origin:
        return update_network_message(
            error.origin.value, error.category, download=error.stage == Stage.DOWNLOAD
        )
    return QCoreApplication.translate("Update", "Failed to update")


def _detail(error: UpdateFailure) -> str:
    message = _failure_message(error)
    if error.origin and error.problem in {Problem.BAD_ARCHIVE, Problem.CHECKSUM}:
        source = "MirrorChyan" if error.origin == Origin.MIRROR else "GitHub"
        message = f"[{source}] {message}"
    if error.code:
        return f"{message} ({error.code})"
    if error.http_status and error.http_status >= 400:
        return f"{message} (HTTP {error.http_status})"
    return message


def describe(result: UpdateResult) -> UpdateResult:
    if result.recovery:
        return replace(
            result,
            message=QCoreApplication.translate(
                "Update", "Recovery incomplete. Original files saved in {path}"
            ).format(path=result.recovery),
        )
    if not result.failures or result.outcome != UpdateOutcome.FAILED:
        return result
    return replace(
        result,
        message="\n".join(_detail(failure) for failure in result.failures),
    )
