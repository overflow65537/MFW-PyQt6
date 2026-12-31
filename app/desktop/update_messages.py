"""Render safe, structured update errors only after an operation is settled."""

from dataclasses import replace

from PySide6.QtCore import QCoreApplication

from app.update.models import Problem, UpdateFailure, UpdateOutcome, UpdateResult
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
    if error.category and error.origin:
        return update_network_message(error.origin.value, error.category)
    return QCoreApplication.translate("Update", "Failed to update")


def describe(result: UpdateResult) -> UpdateResult:
    if not result.failures or result.outcome != UpdateOutcome.FAILED:
        return result
    return replace(
        result,
        message="\n".join(_failure_message(failure) for failure in result.failures),
    )
