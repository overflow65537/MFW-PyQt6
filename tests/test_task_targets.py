"""Stable editor addresses survive delayed row/menu events, never a selection change."""

from unittest.mock import patch

from app.core.item import TaskItem
from app.presentation.task.task_list import merge_visible_order, task_row


def test_aba_rejects_all_old_list_commands_without_a_write(editor):
    c, repo, _ = editor
    api = c.tasks
    original = api.target
    ids = [t.item_id for t in api.get_tasks()]
    for key in ("B", "A"):
        assert c.select_config(key)
        assert api.target != original
        before = repo.load_config(key)
        assert not api.set_checked(original, ["T"], False)
        assert not api.remove(original, "T")
        assert not api.insert(original, [TaskItem("Daily", "new", True, {})])
        assert not api.reorder(original, ids, ids)
        assert not api.mark_options_read(original, "T", ["value"])
        assert not c.options.select_task(original, "T")
        assert repo.load_config(key) == before


def test_delayed_drop_insert_and_bulk_toggle_are_atomic(editor):
    c, repo, _ = editor
    api = c.tasks
    original, ids = api.target, [t.item_id for t in api.get_tasks()]
    created = [TaskItem("Daily", k, True, {}) for k in ("X", "Y")]
    with patch.object(
        c._config_repo, "save_config", wraps=c._config_repo.save_config
    ) as save:
        assert api.insert(original, created, after="T")
        save.assert_called_once()
        save.reset_mock()
        assert api.set_checked(original, ["T", "X", "Y"], False)
        save.assert_called_once()
        assert not any(api.get_task(k).is_checked for k in ("T", "X", "Y"))
    assert not api.reorder(original, ids, ids)
    ids = [t.item_id for t in api.get_tasks()]
    assert not api.reorder(original, ids, list(reversed(ids)))
    before = repo.load_config("A")
    assert not api.remove(original, "Resource")
    assert not api.set_checked(original, ["X", "missing"], True)
    assert not api.set_checked(original, ["X", "X"], True)
    assert not api.insert(original, created, after="gone")
    assert not api.reorder(original, ids, ids[:-1])
    assert not api.reorder(original, ids, ids[:-1] + ["X"])
    assert before == repo.load_config("A")
    assert api.remove(original, "X")
    assert not api.remove(original, "X")
    assert not api.set_checked(original, ["X"], True)
    assert not api.insert(original, [TaskItem("Daily", "Z", True, {})], after="X")
    assert api.get_task("X") is None


def test_hidden_tasks_and_protected_slots_stay_put():
    assert merge_visible_order(
        ["PreTask", "Controller", "A", "hidden", "B", "Post-Action"],
        ["Controller", "A", "B", "Post-Action"],
        ["Controller", "B", "A", "Post-Action"],
    ) == ["PreTask", "Controller", "B", "hidden", "A", "Post-Action"]
    assert not merge_visible_order(["A", "B"], ["A", "B"], ["B", "B"])


def test_task_row_masks_nested_secrets_and_skips_inactive_branches():
    spec = {
        "task": [{"name": "Daily", "option": "mode"}],
        "option": {
            "mode": {
                "cases": [
                    {"name": "A", "option": "key"},
                    {"name": "B", "option": "key"},
                ]
            },
            "key": {
                "type": "input",
                "inputs": [{"name": "pwd", "password": True}, {"name": "n"}],
            },
        },
    }
    task = TaskItem(
        "Daily",
        "T",
        True,
        {
            "mode": {
                "value": "A",
                "branches": {
                    "A": {"key": {"value": {"pwd": "secret", "n": 0}}},
                    "B": {"key": {"value": {"pwd": "hidden", "n": 33}}},
                },
            }
        },
    )
    row = task_row(task, spec)
    assert "secret" not in repr(row) and "hidden" not in repr(row)
    assert "0" in row.summary and "33" not in row.summary


def test_old_queued_signals_do_not_replay_when_switching_back(editor):
    from PySide6.QtWidgets import QApplication

    c, _, signals = editor
    events = []
    c.view_signals.task_modified.connect(events.append)
    assert c.tasks.set_checked(c.tasks.target, ["T"], False)
    assert c.select_config("B")
    assert c.select_config("A")
    QApplication.processEvents()
    assert signals == ["A"]
    assert events == []
    assert not c.tasks.get_task("T").is_checked
