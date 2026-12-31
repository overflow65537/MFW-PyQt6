"""Task sharing must never rely on the active editor's declarations."""

import json
from copy import deepcopy

import pytest
from cryptography.fernet import Fernet

from app.core.item import TaskItem
from app.core.utils.active_options import OptionResolver
from app.core.utils.option_presets import preset_options
from app.core.utils.pipeline_helper import merge_overrides
from app.utils.config_share import decode_share_payload, shareable_options


def _bundle(root):
    path = root / "bundle B" / "interface.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["version"] = "v2.3.4"
    data["import"] = ["options.jsonc"]
    data["task"][0]["option"] = ["mode", "hotkey", "pin"]
    # The later definition changes a normal input into a password.
    data["option"] = {"login": {"type": "input", "inputs": [{"name": "token"}]}}
    path.write_text(json.dumps(data), encoding="utf-8")
    fragment = path.with_name("options.jsonc")
    fragment.write_text(
        json.dumps(
            {
                "option": {
                    "mode": {
                        "type": "switch",
                        "cases": [
                            {"name": "Y", "option": "login"},
                            {"name": "N", "option": ["login"]},
                        ],
                    },
                    "login": {
                        "type": "input",
                        "inputs": [
                            {"name": "token", "password": True},
                            {"name": "user"},
                        ],
                    },
                    "hotkey": {"type": "hotkey", "hotkeys": [{"name": "key"}]},
                    "pin": {
                        "type": "input",
                        "inputs": [{"name": "pin", "password": True}],
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    return fragment


def test_share_resolves_the_target_bundle_and_filters_both_branches(editor, tmp_path):
    c, repo, _ = editor
    _bundle(tmp_path)
    encrypted = Fernet(Fernet.generate_key()).encrypt(b"private").decode()
    raw = repo.get("B")
    task = next(t for t in raw.tasks if t.item_id == "T")
    task.task_option = {
        "mode": {
            "value": "Yes",
            "branches": {
                "Yes": {"login": {"value": {"user": "public", "token": encrypted}}},
                "No": {"login": {"user": "inactive", "token": "old plaintext"}},
                "removed": {"login": {"user": "removed"}},
            },
        },
        "hotkey": {"value": {"key": "Ctrl+G", "removed": "secret"}},
        "pin": "123456",
        "old_option": {"value": "secret"},
        "_run_rule_state": {"successes": ["private"]},
    }
    raw.tasks.append(
        TaskItem(
            "BuiltinExternalNotification",
            "N",
            False,
            {"external_notice": {"value": {"text": "send me"}}},
            task_source="builtin",
            builtin_key="external_notification",
        )
    )
    assert repo.save_config("B", raw.to_dict())
    before = repo.load_config("B")
    binding = c.options.binding
    payload = decode_share_payload(c.configs.share("B"))
    assert c.options.binding == binding
    assert repo.load_config("B") == before
    assert (payload.bundle, payload.resource_version) == ("B", "v2.3.4")
    daily, builtin = payload.tasks
    options = daily["task_option"]
    assert set(options) == {"mode", "hotkey"}
    assert options["hotkey"] == {"value": {"key": "Ctrl+G"}}
    branches = options["mode"]["branches"]
    assert set(branches) == {"Yes", "No"}
    assert branches["Yes"]["login"]["value"] == {"user": "public"}
    assert branches["No"]["login"]["value"] == {"user": "inactive"}
    assert builtin["builtin_key"] == "external_notification"
    assert builtin["task_option"]["external_notice"]["value"] == {"text": "send me"}
    assert not builtin["is_checked"]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (None, FileNotFoundError),
        ("{", ValueError),
        ("[]", TypeError),
        ('{"option":false}', ValueError),
        ('{"option":{"pin":{"type":"input","inputs":[{}]}}}', ValueError),
        ('{"option":{"mode":{"type":"switch","cases":[null]}}}', ValueError),
    ],
)
def test_share_fails_closed_on_incomplete_imports(editor, tmp_path, content, expected):
    c, _, _ = editor
    fragment = _bundle(tmp_path)
    if content is None:
        fragment.unlink()
    else:
        fragment.write_text(content, encoding="utf-8")
    with pytest.raises(expected):
        c.configs.share("B")
    assert c.configs.current_config_id == "A"


def test_old_shares_are_filtered_again_before_creating_the_target(editor, tmp_path):
    c, repo, _ = editor
    _bundle(tmp_path)
    shared = [
        {
            "name": "Daily",
            "task_option": {
                "pin": {"value": "old secret"},
                "mode": {
                    "value": "Y",
                    "branches": {
                        "Y": {
                            "login": {"value": {"token": "old secret", "user": "keep"}}
                        }
                    },
                },
                "removed": "old secret",
            },
        }
    ]
    original = deepcopy(shared)
    key = c.create_config(
        c.configs.target, c.configs.template("B"), "import", None, shared
    )
    assert key and c.configs.current_config_id == key
    persisted = repo.load_config(key)
    assert "old secret" not in repr(persisted)
    assert "keep" in repr(persisted)
    assert shared == original


def test_missing_or_unrecognized_fields_are_not_copied():
    spec = {
        "task": [{"name": "T", "option": ["pair", "one", "count"]}],
        "option": {
            "pair": {"type": "input", "inputs": [{"name": "a"}, {"name": "b"}]},
            "one": {"type": "input", "inputs": [{"name": "text"}]},
            "count": {"type": "input", "inputs": [{"name": "n"}]},
        },
    }
    saved = {
        "pair": {"value": "ambiguous"},
        "one": {"value": {"text": {"nested": "private"}}},
        "count": 0,
        "removed": "private",
    }
    assert shareable_options(saved, interface=spec, task_name="T") == {
        "count": {"value": {"n": 0}}
    }
    assert shareable_options(saved, interface=spec, task_name="removed") == {}


@pytest.mark.parametrize("wrapped", [False, True])
def test_field_named_value_uses_the_same_shape_in_presets_sharing_and_execution(
    wrapped,
):
    task = {"name": "T", "option": ["pair"]}
    options = {
        "pair": {
            "type": "input",
            "inputs": [
                {"name": "value"},
                {"name": "secret", "password": True},
                {"name": "user", "default": "guest"},
            ],
            "pipeline_override": {"Start": {"text": "{value} for {user}"}},
        }
    }
    spec = {"task": [task], "option": options}
    original = {"value": "old", "secret": "private"}
    saved = {"pair": {"value": original} if wrapped else original}
    updated = preset_options(
        task, saved, {"pair": {"value": "new", "secret": "ignored"}}, options
    )
    public = shareable_options(updated, interface=spec, task_name="T")
    assert public == {"pair": {"value": {"value": "new", "user": "guest"}}}
    active = OptionResolver(spec, "", "").for_task("T", updated)
    assert active["pair"]["value"]["secret"] == "private"
    pipeline = {}
    merge_overrides(pipeline, options, active, None)
    assert pipeline == {"Start": {"text": "new for guest"}}
    assert original == {"value": "old", "secret": "private"}
