import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from app.utils.startup_strategy import (
    ExistingInstanceAction,
    Recovery,
    ReuseExistingCommand,
    decide_existing_instance_action,
    decide_reuse_existing_command,
    recover_instance,
    reuse_instance,
)
from mfw_cli import StartupOptions


class ExistingInstanceStrategyTests(unittest.TestCase):
    def test_new_process_always_starts_when_no_instance_exists(self) -> None:
        for reuse_existing in (False, True):
            for force_restart in (False, True):
                with self.subTest(
                    reuse_existing=reuse_existing,
                    force_restart=force_restart,
                ):
                    self.assertEqual(
                        ExistingInstanceAction.START,
                        decide_existing_instance_action(
                            existing_instance=False,
                            reuse_existing=reuse_existing,
                            force_restart=force_restart,
                        ),
                    )

    def test_existing_instance_uses_compatibility_matrix(self) -> None:
        cases = (
            (False, False, ExistingInstanceAction.ACTIVATE),
            (False, True, ExistingInstanceAction.RESTART),
            (True, False, ExistingInstanceAction.REUSE),
            (True, True, ExistingInstanceAction.REUSE),
        )
        for reuse_existing, force_restart, expected in cases:
            with self.subTest(
                reuse_existing=reuse_existing,
                force_restart=force_restart,
            ):
                self.assertEqual(
                    expected,
                    decide_existing_instance_action(
                        existing_instance=True,
                        reuse_existing=reuse_existing,
                        force_restart=force_restart,
                    ),
                )

    def test_reuse_only_runs_when_direct_run_is_explicit(self) -> None:
        cases = (
            (False, None, ReuseExistingCommand.ACTIVATE),
            (False, "config-a", ReuseExistingCommand.SWITCH_CONFIG),
            (True, None, ReuseExistingCommand.RUN),
            (True, "config-a", ReuseExistingCommand.RUN),
        )
        for direct_run, config_id, expected in cases:
            with self.subTest(direct_run=direct_run, config_id=config_id):
                self.assertEqual(
                    expected,
                    decide_reuse_existing_command(
                        direct_run=direct_run,
                        config_id=config_id,
                    ),
                )


@pytest.mark.parametrize(
    "options,expected",
    [
        (StartupOptions(force_restart=True), call.activate()),
        (StartupOptions(config_id="A"), call.switch_config("A")),
        (
            StartupOptions(config_id="A", direct_run=True),
            call.run("A", force_restart=False),
        ),
        (
            StartupOptions(direct_run=True, force_restart=True),
            call.run(None, force_restart=True),
        ),
    ],
)
@pytest.mark.parametrize(
    "status,code",
    [("accepted", 0), ("ok", 0), ("busy", 2), ("invalid", 1), ("error", 1)],
)
def test_reuse_sends_exactly_one_command(options, expected, status, code):
    client = Mock()
    response = SimpleNamespace(
        succeeded=status in {"ok", "accepted"}, status=status, code=status
    )
    client.run.return_value = client.switch_config.return_value = (
        client.activate.return_value
    ) = response
    assert reuse_instance(client, options) == code
    assert client.method_calls == [expected]


def test_reuse_unexpected_error_never_attempts_restart():
    client = Mock()
    client.activate.side_effect = RuntimeError
    assert reuse_instance(client, StartupOptions()) == 3
    assert client.method_calls == [call.activate()]


class FakeClock:
    def __init__(self):
        self.delays = []

    def now(self):
        return sum(self.delays)

    async def wait(self, duration):
        self.delays.append(duration)


@pytest.fixture
def recovery():
    clock = FakeClock()
    guard = Mock()
    guard.owner.return_value = b"owner"
    guard.try_activate.return_value = False
    guard.acquire.return_value = False
    guard.shutdown_owner.return_value = True
    guard.terminate_owner.return_value = False

    def run(action=ExistingInstanceAction.RESTART, timeout=10):
        return asyncio.run(
            recover_instance(
                guard,
                b"owner",
                action,
                timeout=timeout,
                clock=clock.now,
                sleep=clock.wait,
            )
        )

    return guard, clock, run


def test_duplicate_activates_without_shutdown(recovery):
    guard, clock, run = recovery
    guard.try_activate.side_effect = [False, False, True]
    assert run(ExistingInstanceAction.ACTIVATE) == Recovery.ACTIVATED
    assert clock.delays == [0.4, 0.4]
    guard.shutdown_owner.assert_not_called()
    guard.terminate_owner.assert_not_called()


def test_failed_activation_requests_shutdown_once_and_holds_the_lock(recovery):
    guard, clock, run = recovery
    guard.acquire.side_effect = [False, False, True]
    assert run(ExistingInstanceAction.ACTIVATE) == Recovery.ACQUIRED
    assert guard.try_activate.call_count == 3
    guard.shutdown_owner.assert_called_once_with(b"owner")
    assert clock.delays == [0.4, 0.4, 0.25]
    guard.terminate_owner.assert_not_called()
    guard.close.assert_not_called()


@pytest.mark.parametrize("immediate", [True, False])
def test_force_restart_tries_lock_even_at_zero_timeout(recovery, immediate):
    guard, clock, run = recovery
    guard.acquire.side_effect = [True] if immediate else [False, True]
    assert run(timeout=0) == Recovery.ACQUIRED
    assert not clock.delays
    guard.try_activate.assert_not_called()
    assert guard.shutdown_owner.call_count == (0 if immediate else 1)
    guard.terminate_owner.assert_not_called()


def test_changed_owner_prevents_shutdown_or_termination(recovery):
    guard, _, run = recovery
    guard.shutdown_owner.return_value = False
    assert run() == Recovery.CHANGED
    guard.shutdown_owner.return_value = True
    guard.owner.return_value = b"replacement"
    assert run() == Recovery.CHANGED
    guard.terminate_owner.assert_not_called()


def test_timeout_rechecks_lock_after_process_exit(recovery):
    guard, clock, run = recovery
    guard.terminate_owner.return_value = True
    guard.acquire.side_effect = [False] * 4 + [True]
    assert run(timeout=0.5) == Recovery.ACQUIRED
    assert clock.delays == [0.25, 0.25]
    guard.terminate_owner.assert_called_once_with(b"owner")


def test_recovery_cannot_exceed_the_grace_period_if_permission_denied(recovery):
    guard, clock, run = recovery
    assert run() == Recovery.FAILED
    assert clock.delays == [0.25] * 40
    guard.shutdown_owner.assert_called_once_with(b"owner")
    guard.terminate_owner.assert_called_once_with(b"owner")


def test_release_during_socket_connect_keeps_acquired_lock(recovery):
    guard, clock, run = recovery
    guard.acquire.side_effect = [False, True]
    guard.shutdown_owner.return_value = False
    assert run() == Recovery.ACQUIRED
    assert not clock.delays
    guard.terminate_owner.assert_not_called()
