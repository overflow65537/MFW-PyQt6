from copy import deepcopy

from app.core.utils.active_options import OptionResolver
from app.core.utils.pipeline_helper import get_pipeline_override_from_task_option


def test_scope_filtering_uses_current_declarations_and_context():
    interface = {
        "setting": [{"option": ["server", "common"]}],
        "resource": [{"name": "TW", "option": ["server", "device"]}],
        "controller": [{"name": "Android", "option": ["server", "common"]}],
        "option": {
            "server": {"resource": ["CN"]},
            "common": {},
            "device": {"controller": "Win32"},
            "removed": {},
        },
    }
    saved = {"server": "CN", "common": "on", "device": "local", "removed": "on"}
    resolver = OptionResolver(interface, "Android", "TW")
    assert resolver.settings(saved) == {"common": "on"}
    assert resolver.for_scope("controller", saved) == {"common": "on"}
    assert resolver.for_scope("resource", saved) == {}
    assert OptionResolver(interface, "Android", "CN").settings(saved)["server"] == "CN"


def test_only_selected_declared_nested_options_contribute_overrides():
    interface = {
        "task": [{"name": "Daily", "option": ["mode"]}],
        "option": {
            "mode": {"type": "switch", "cases": [
                {"name": "y", "option": ["allowed", "blocked"]},
                {"name": "n", "option": "inactive"},
            ]},
            **{
                name: {"cases": [{"name": "on", "pipeline_override": {name: {"enabled": True}}}]}
                for name in ["allowed", "blocked", "inactive", "removed"]
            },
        },
    }
    interface["option"]["blocked"]["resource"] = "CN"
    saved = {
        "mode": {"value": "Yes", "branches": {
            "Yes": {"allowed": {"value": "on", "hidden": True}, "blocked": {"value": "on"}},
            "No": {"inactive": {"value": "on"}},
        }},
        "removed": "on",
    }
    before = deepcopy(saved)
    active = OptionResolver(interface, "Android", "TW").for_task("Daily", saved)
    assert get_pipeline_override_from_task_option(interface, active) == {"allowed": {"enabled": True}}
    assert saved == before
