"""Snapshot behavior is verified through persisted edits and public run outcomes."""

import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import threading
from unittest.mock import patch

from core_case import CoreCase, fake_native
from app.core.item import TaskItem
from app.core.model import Outcome, Phase
from app.core.runner.maafw import TaskRunResult
from app.core.runner.inputs import read_inputs
from app.core.run_rule import default_run_rule_config


def daily():
    rule = default_run_rule_config()
    rule["enabled"] = True
    return TaskItem("Daily", "T", True, {"_speedrun_config": rule})


class TaskFlowRuntimeSnapshotTests(CoreCase):
    async def test_config_switch_and_same_task_names_cannot_change_owning_bundle(self):
        for key in ("A", "B"):
            self.write(key=key, interface={"languages": {"zh_cn": "messages.json"}})
            (self.root / f"bundle {key}/messages.json").write_text(
                json.dumps({"hello": f"Hello {key}"})
            )
        b_native = fake_native()
        b = self.make_core("B", native=b_native)
        a_result, b_result = await asyncio.gather(self.core.run(), b.run())
        self.assertTrue(a_result.ok and b_result.ok)
        self.assertNotEqual(a_result.run_id, b_result.run_id)
        self.native.run_task.assert_called_once_with("EntryA", {})
        b_native.run_task.assert_called_once_with("EntryB", {})
        a_inputs = read_inputs(self.repo, self.root, "A")
        b_inputs = read_inputs(self.repo, self.root, "B")
        for key, inputs in (("A", a_inputs), ("B", b_inputs)):
            self.assertEqual(
                "Hello " + key, inputs.builtins.i18n_service.translate_text("$hello")
            )
            self.assertEqual("project " + key, inputs.interface["name"])
        self.assertEqual("B", self.repo.load_main_config()["curr_config_id"])

    async def test_background_defaults_use_target_resource_without_editor_save(self):
        self.write(
            interface={
                "task": [
                    {"name": "Daily", "entry": "EntryA", "option": ["new", "other"]}
                ],
                "option": {
                    "new": {
                        "resource": "Default",
                        "cases": [
                            {
                                "name": "on",
                                "pipeline_override": {"Claim": {"enabled": True}},
                            }
                        ],
                    },
                    "other": {
                        "resource": "B",
                        "cases": [
                            {
                                "name": "on",
                                "pipeline_override": {"Other": {"enabled": True}},
                            }
                        ],
                    },
                },
            }
        )
        original = self.repo.config_path("A").read_bytes()
        self.assertTrue((await self.core.run()).ok)
        self.native.run_task.assert_called_once_with(
            "EntryA", {"Claim": {"enabled": True}}
        )
        self.assertEqual(original, self.repo.config_path("A").read_bytes())

    async def test_rule_write_merges_current_edits_and_does_not_restore_a_deleted_task(
        self,
    ):
        for remove in (True, False):
            with self.subTest(remove=remove):
                self.write([daily(), TaskItem("Daily", "two", True, {})])
                entered, release = threading.Event(), threading.Event()

                def submit(*args):
                    entered.set()
                    release.wait(3)
                    return TaskRunResult.SUCCEEDED

                self.native.run_task.side_effect = submit
                job = asyncio.create_task(self.core.run())
                await self.wait_for(entered)
                try:

                    def edit(config):
                        config.tasks[-1].is_checked = False
                        config.tasks[-1].task_option["other"] = "edited"
                        if remove:
                            del config.tasks[2]
                        else:
                            config.tasks[2].task_option["_speedrun_config"][
                                "enabled"
                            ] = False
                            config.tasks[2].task_option["ui"] = True
                        return True

                    self.repo.update("A", edit)
                finally:
                    release.set()
                result = await job
                self.assertEqual(["T", "two"], [t.task_id for t in result.tasks])
                tasks = self.repo.get("A").tasks
                self.assertFalse(tasks[-1].is_checked)
                self.assertEqual("edited", tasks[-1].task_option["other"])
                if remove:
                    self.assertNotIn("T", [t.item_id for t in tasks])
                else:
                    options = tasks[2].task_option
                    self.assertTrue(options["ui"])
                    self.assertFalse(options["_speedrun_config"]["enabled"])
                    self.assertEqual(1, len(options["_run_rule_state"]["successes"]))

    async def test_invalid_task_definitions_are_skipped_in_queue_order(self):
        self.write(
            [
                TaskItem("Daily", "first", True, {}),
                TaskItem("Removed", "old", True, {}),
                TaskItem("Duplicate", "dup", True, {}),
                TaskItem("NoEntry", "empty", True, {}),
                TaskItem("Daily", "last", True, {}),
            ],
            interface={
                "task": [
                    {"name": "Daily", "entry": "Entry"},
                    {"name": "Duplicate", "entry": "A"},
                    {"name": "Duplicate", "entry": "B"},
                    {"name": "NoEntry"},
                ]
            },
        )
        result = await self.core.run()
        self.assertEqual(Outcome.SUCCEEDED, result.outcome)
        self.assertEqual(
            [
                ("first", Outcome.SUCCEEDED, ""),
                ("old", Outcome.SKIPPED, "INVALID_TASK"),
                ("dup", Outcome.SKIPPED, "INVALID_TASK"),
                ("empty", Outcome.SKIPPED, "MISSING_ENTRY"),
                ("last", Outcome.SUCCEEDED, ""),
            ],
            [(t.task_id, t.outcome, t.code) for t in result.tasks],
        )
        self.assertEqual(
            ["Entry", "Entry"], [d["entry"] for d in self.data("task_started")]
        )
        self.assertFalse(self.data("error"))

    async def test_invalid_option_after_stale_task_still_blocks_the_whole_run(self):
        self.write(
            [
                TaskItem("Daily", "first", True, {}),
                TaskItem("Removed", "old", True, {}),
                TaskItem("Flags", "last", True, {"flags": {"value": []}}),
            ],
            interface={
                "task": [
                    {"name": "Daily", "entry": "Daily"},
                    {"name": "Flags", "entry": "Flags", "option": ["flags"]},
                ],
                "option": {
                    "flags": {
                        "type": "checkbox", "min_count": 1, "cases": [{"name": "x"}]
                    }
                },
            },
        )
        result = await self.core.run()
        self.assertEqual("INVALID_OPTION", result.code)
        self.assertIn("flags", result.detail)
        self.assertFalse(result.started)
        self.assertFalse(result.tasks)
        self.native.run_task.assert_not_called()

    async def test_checkbox_limits_apply_only_to_active_branch_and_scope(self):
        interface = {
            "task": [{"name": "Daily", "entry": "Entry", "option": ["parent"]}],
            "setting": [{"option": ["other"]}],
            "option": {
                "parent": {
                    "cases": [{"name": "off"}, {"name": "on", "option": ["flags"]}]
                },
                "flags": {"type": "checkbox", "min_count": 1, "cases": [{"name": "x"}]},
                "other": {"type": "checkbox", "min_count": 1, "resource": ["B"]},
            },
        }
        parent = {
            "value": "off",
            "branches": {"on": {"flags": {"value": [], "hidden": True}}},
        }
        for choice, flags, ok in (
            ("off", [], True),
            ("on", [], False),
            ("on", ["x"], True),
        ):
            parent["value"] = choice
            parent["branches"]["on"]["flags"]["value"] = flags
            self.write(
                [TaskItem("Daily", "T", True, {"parent": deepcopy(parent)})],
                interface=interface,
            )
            result = await self.core.run()
            self.assertEqual(ok, result.ok)
            if not ok:
                self.assertEqual("INVALID_OPTION", result.code)
                self.assertIn("flags", result.detail)

    async def test_filtered_pretask_uses_original_index_and_precedes_resource_load(
        self,
    ):
        marker = self.root / "bundle A/result.txt"
        self.write(
            [
                TaskItem(
                    "PreTask",
                    "PreTask",
                    True,
                    {
                        "pretask_entries": [
                            {"options": {"mode": "wrong"}},
                            {"options": {"mode": "correct"}},
                        ],
                    },
                ),
                TaskItem("Daily", "T", True, {}),
            ],
            interface={
                "option": {"mode": {"cases": [{"name": "correct"}]}},
                "pretask": [
                    {"resource": ["B"], "exec": "skipped"},
                    {
                        "resource": ["Default"],
                        "exec": sys.executable,
                        "option": ["mode"],
                        "args": [
                            "-c",
                            "import sys;from pathlib import Path;Path('result.txt').write_text(sys.argv[1])",
                        ],
                    },
                ],
            },
        )
        self.native.load_resource.side_effect = lambda *args: marker.exists()
        result = await self.core.run()
        self.assertTrue(result.ok, result)
        self.assertEqual({"mode": "correct"}, json.loads(marker.read_text()))
        self.assertEqual([{"index": 1}], self.data("pretask"))

    async def test_pretask_path_and_flattened_active_option_values(self):
        options = {
            "toggle": {
                "value": "Yes",
                "branches": {
                    "Yes": {"login": {"value": {"token": "my-password"}}},
                    "No": {"other": {"value": "inactive"}},
                },
            },
            "flags": {"value": ["A"]},
        }
        self.write(
            [
                TaskItem(
                    "PreTask",
                    "PreTask",
                    True,
                    {"pretask_entries": [{"options": options}]},
                ),
                TaskItem("Daily", "T", True, {}),
            ],
            interface={
                "option": {
                    "toggle": {
                        "type": "switch",
                        "cases": [
                            {"name": "Y", "option": "login"},
                            {"name": "N", "option": "other"},
                        ],
                    },
                    "login": {
                        "type": "input",
                        "inputs": [
                            {"name": "token", "password": True},
                            {"name": "count", "default": "2", "pipeline_type": "int"},
                        ],
                    },
                    "flags": {"type": "checkbox", "cases": [{"name": "A"}]},
                    "other": {"cases": [{"name": "inactive"}]},
                    "mode": {"cases": [{"name": "default"}]},
                    "hidden": {"controller": ["Android"], "cases": [{"name": "hide"}]},
                },
                "pretask": [
                    {
                        "exec": Path(sys.executable).stem,
                        "option": ["toggle", "flags", "mode", "hidden"],
                        "args": [
                            "-c",
                            (
                                "import sys,json;from pathlib import Path;"
                                "Path('out').write_text(sys.argv[1]);print(sys.argv[1]);"
                                "login=json.loads(sys.argv[1])['login'];"
                                "print('ok',login['token']);"
                                "print(json.dumps(login),file=sys.stderr)"
                            ),
                        ],
                    }
                ],
            },
        )
        path = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
        with patch.dict(os.environ, PATH=path):
            result = await self.core.run()
        self.assertTrue(result.ok, result)
        self.assertEqual(
            {
                "toggle": "Y",
                "login": {"token": "my-password", "count": "2"},
                "flags": ["A"],
                "mode": "default",
            },
            json.loads((self.root / "bundle A/out").read_text()),
        )
        self.assertNotIn("my-password", str(self.data("log")))
        self.assertIn("ok ******", str(self.data("log")))
        self.assertIn('"count": "2"', str(self.data("log")))

    async def test_pretask_stop_does_not_wait_for_inherited_output_handles(self):
        import psutil

        marker = self.root / "bundle A/child"
        script = (
            "import subprocess,sys,time;from pathlib import Path;"
            "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(8)'],"
            "stdout=sys.stdout,stderr=sys.stderr);"
            "Path('child').write_text(str(p.pid));time.sleep(8)"
        )
        self.write(
            interface={"pretask": [{"exec": sys.executable, "args": ["-c", script]}]}
        )
        task = asyncio.create_task(self.core.run())
        async with asyncio.timeout(5):
            while not (marker.exists() and marker.stat().st_size):
                self.assertFalse(task.done())
                await asyncio.sleep(0.02)
        child = psutil.Process(int(marker.read_text()))
        try:
            result = await asyncio.wait_for(self.core.stop(), 3)
            assert result is not None
            self.assertEqual(Outcome.CANCELLED, result.outcome)
            self.assertIs(await task, result)
            with self.repo.execution("A"):
                pass
            self.native.load_resource.assert_not_called()
            await asyncio.to_thread(child.wait, 2)
        finally:
            if child.is_running():
                child.kill()

    async def test_callback_and_snapshot_mask_password_even_for_echoing_programs(self):
        secret = "hidden-demo-password"
        interface = {
            "task": [{"name": "Daily", "entry": "Entry", "option": ["cred"]}],
            "option": {
                "cred": {
                    "type": "input",
                    "inputs": [{"name": "token", "password": True}],
                    "pipeline_override": {"Test": {"text": "{token}"}},
                }
            },
        }
        self.write(
            [TaskItem("Daily", "T", True, {"cred": {"value": {"token": secret}}})],
            interface=interface,
        )
        seen = []

        def submit(entry, override):
            self.native.callback(
                {"name": "agent", "details": "echo " + secret, "index": 0}
            )
            self.native.callback(
                {
                    "name": "node",
                    "details": {"secret": secret},
                    "message": "Node.Test.Starting",
                }
            )
            self.native.callback(
                {"name": "context", "details": secret, "display": ["log"]}
            )
            return TaskRunResult.SUCCEEDED

        self.native.run_task.side_effect = submit
        with (
            patch(
                "app.core.utils.option_secret.decrypt_secret_text",
                side_effect=lambda v: v,
            ),
            patch(
                "app.core.runner.inputs.decrypt_secret_text", side_effect=lambda v: v
            ),
        ):
            result = await self.core.run(
                on_snapshot=lambda _, c: seen.append(c.to_dict())
            )
        self.assertTrue(result.ok)
        self.assertNotIn(secret, repr(seen))
        self.assertNotIn(secret, repr([event.data for event in self.events]))
        self.assertEqual("echo ******", self.data("agent_log")[0]["text"])

    async def test_redaction_keeps_routing_keys_and_typed_events_intact(self):
        self.write([TaskItem("Daily", "T1", True, {})])

        def submit(*_):
            self.native.callback(
                {
                    "name": "context",
                    "message": "Node.Action.Starting",
                    "details": "T1",
                    "display": ["log"],
                }
            )
            return TaskRunResult.FAILED

        self.native.run_task.side_effect = submit
        with patch(
            "app.core.runner.inputs.RunInputs.secrets",
            return_value=("T1", "e", "l", "a", "F", "1"),
        ):
            result = await self.core.run()
        self.assertIs(result.outcome, Outcome.FAILED)
        self.assertIs(self.data("phase")[-1]["phase"], Phase.FINISHING)
        self.assertEqual(self.data("run_started")[0]["task_ids"], ["T1"])
        finished = self.data("task_finished")[0]
        self.assertIs(finished["outcome"], Outcome.FAILED)
        self.assertEqual(finished["code"], "TASK_FAILED")
        payload = next(
            v["payload"] for v in self.data("native") if v["payload"].get("message")
        )
        self.assertEqual(payload["name"], "context")
        self.assertEqual(payload["message"], "Node.Action.Starting")
        self.assertEqual(payload["display"], ["log"])
        self.assertEqual(payload["details"], "******")

    async def test_public_callbacks_are_on_loop_and_old_native_callback_is_discarded(
        self,
    ):
        self.write()
        first = []
        thread = threading.get_ident()
        observed = []

        def submit(*args):
            first.append(self.native.callback)
            self.native.callback({"name": "agent", "index": 0, "details": "normal"})
            return TaskRunResult.SUCCEEDED

        self.native.run_task.side_effect = submit
        core = self.make_core(
            native=self.native,
            on_event=lambda e: observed.append((threading.get_ident(), e)),
        )
        result = await core.run()
        self.assertTrue(result.ok)
        first[0]({"name": "agent", "index": 0, "details": "stale"})
        await core.run()
        self.assertTrue(all(t == thread for t, _ in observed))
        self.assertEqual(
            ["normal", "normal"],
            [e.data["text"] for _, e in observed if e.kind == "agent_log"],
        )

    async def test_notification_precedes_next_task_and_uses_only_requested_images(self):
        self.write(
            [
                TaskItem(
                    "BuiltinExternalNotification",
                    "N",
                    True,
                    {"include_screenshot": {"value": "Yes"}},
                    "builtin",
                    "external_notification",
                ),
                TaskItem("Daily", "T", True, {}),
            ]
        )
        result = await self.core.run()
        self.assertEqual(Outcome.SUCCEEDED, result.outcome)
        self.native.screencap_test.assert_called_once()
        notification = next(
            e for e in self.events if e.kind == "notification_requested"
        )
        self.assertIsNone(notification.image)
        self.assertLess(
            notification.seq,
            next(
                e.seq
                for e in self.events
                if e.kind == "task_started" and e.task_id == "T"
            ),
        )
        self.events.clear()
        result = await self.core.run(
            images=frozenset({"notification_requested", "run_summary"})
        )
        self.assertTrue(result.ok)
        images = [e.kind for e in self.events if e.image]
        self.assertEqual(["notification_requested", "run_summary"], images)

    async def test_failure_detail_is_scrubbed_before_and_after_native_setup(self):
        from app.core.model import CoreError

        self.write()
        error = CoreError("INVALID_TASK", "Cannot use secret-token")
        for target in ("app.core.core.build_plan", "app.core.runner.run.Run.prepare"):
            with (
                self.subTest(target=target),
                patch(
                    "app.core.runner.inputs.RunInputs.secrets",
                    return_value=("secret-token",),
                ),
                patch(target, side_effect=error),
            ):
                result = await self.core.run()
                self.assertEqual(result.detail, "Cannot use ******")
                self.assertEqual(self.data("error")[-1]["detail"], result.detail)
