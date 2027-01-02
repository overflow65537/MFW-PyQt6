"""Start real independent interpreters. The source entry uses its own installation."""

import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

from core_case import write_case
from app.core.item import TaskItem

ROOT = Path(__file__).resolve().parents[1]


def builtin(key="N", text="通知测试"):
    return TaskItem(
        "BuiltinExternalNotification",
        key,
        True,
        {
            "external_notice": {"value": {"text": text}},
            "include_screenshot": {"value": "Yes"},
        },
        "builtin",
        "external_notification",
    )


def wait(seconds):
    return TaskItem(
        "BuiltinWaitDuration",
        "W",
        True,
        {"duration": {"value": {"seconds": seconds}}},
        "builtin",
        "wait_duration",
    )


def command(root, *args):
    if os.environ.get("MFW_TEST_EXECUTABLE"):
        return [str(root / "MFW.exe"), "--cli", *args]
    return [sys.executable, str(root / "main.py"), "--cli", *args]


@pytest.fixture
def env(tmp_path):
    if executable := os.environ.get("MFW_TEST_EXECUTABLE"):
        # CLI paths are relative to the executable. Keep test data out of the artifact.
        package = Path(executable).resolve(strict=True).parent
        shutil.copytree(package, tmp_path, dirs_exist_ok=True)
        return {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    shutil.copyfile(ROOT / "main.py", tmp_path / "main.py")
    # Force imports to fail even when the desktop is installed in this interpreter.
    (tmp_path / "sitecustomize.py").write_text(
        """
import sys
class Block:
    @staticmethod
    def find_spec(fullname,*_):
        blocked=("PySide6","PyQt","qasync","qfluentwidgets","app.desktop","app.view",
                 "app.utils.notice","app.update","app.common.config")
        if "list" in sys.argv:
            blocked+=("maa","app.core.core","sentry_sdk")
        if fullname.startswith(blocked):
            raise RuntimeError("unexpected desktop import: "+fullname)
sys.meta_path.insert(0,Block)
""",
        encoding="utf-8",
    )
    return {
        **os.environ,
        "PYTHONPATH": os.pathsep.join((str(tmp_path), str(ROOT))),
        "PYTHONUTF8": "1",
    }


def cli(tmp_path, env, *args, code=0):
    p = subprocess.run(
        command(tmp_path, *args),
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        timeout=20,
    )
    assert p.returncode == code, (p.stdout, p.stderr)
    return [json.loads(line) for line in p.stdout.splitlines()]


def test_list_is_readonly_without_importing_the_runner_or_native_runtime(tmp_path, env):
    assert cli(tmp_path, env, "config", "list") == [[]]
    assert not (tmp_path / "config").exists()
    repo = write_case(tmp_path)
    before = repo.main_config_path.read_bytes()
    assert cli(tmp_path, env, "config", "list") == [
        [{"config_id": "A", "name": "测试 A"}]
    ]
    assert repo.main_config_path.read_bytes() == before


def test_noninteractive_wait_ignores_post_actions_and_reports_only_notification_intent(
    tmp_path, env
):
    marker = tmp_path / "should-not-exist"
    post = TaskItem(
        "Post-Action",
        "Post-Action",
        True,
        {
            "run_program": True,
            "always_run": True,
            "program_path": sys.executable,
            "program_args": "-c \"from pathlib import Path; Path('should-not-exist').touch()\"",
            "run_other": True,
            "target_config": "B",
        },
    )
    repo = write_case(tmp_path, tasks=[builtin(), wait(0), post])
    settings = tmp_path / "config/config.json"
    data = json.loads(settings.read_text())
    data["Notice"] = {"notice_send_screenshot": True, "key": "do-not-log-123"}
    settings.write_text(json.dumps(data))
    result = cli(tmp_path, env, "run", "--config", "A", "--wait")
    request = [e for e in result if e.get("kind") == "notification_requested"]
    assert len(request) == 1
    assert request[0]["data"] == {
        "title": "MFW",
        "text": "通知测试",
        "include_screenshot": True,
    }
    assert request[0]["task_id"] == "N"
    assert "do-not-log-123" not in str(result)
    assert not marker.exists()
    assert not (tmp_path / "debug").exists()
    assert [t["task_id"] for t in result[-1]["tasks"]] == ["N", "W"]
    assert result[-1]["type"] == "result" and result[-1]["outcome"] == "succeeded"
    assert all(e.get("config_id") == "A" for e in result)
    assert repo.load_main_config()["curr_config_id"] == "B"
    with repo.execution("A"):
        pass
    one = cli(tmp_path, env, "run", "--config", "A", "--task", "N")
    assert [t["task_id"] for t in one[-1]["tasks"]] == ["N"]


def test_single_unavailable_task_skips_pretasks_and_other_tasks(tmp_path, env):
    write_case(
        tmp_path,
        tasks=[TaskItem("Removed", "old", True, {}), wait(0)],
        interface={"pretask": [{"exec": "must-not-run"}]},
    )
    events = cli(tmp_path, env, "run", "--config", "A", "--task", "old")
    result = events[-1]
    assert result["outcome"] == "skipped" and not result["started"]
    assert [(t["task_id"], t["outcome"], t["code"]) for t in result["tasks"]] == [
        ("old", "skipped", "INVALID_TASK")
    ]
    assert not any(e.get("kind") in {"pretask", "task_started", "error"} for e in events)


def test_headless_needs_confirmation_and_invalid_configuration_are_distinct(
    tmp_path, env
):
    repo = write_case(tmp_path, tasks=[builtin()], trusted=False)
    data = cli(tmp_path, env, "run", "--config", "A", "--wait", code=3)
    assert data[-1]["code"] == "NEEDS_CONFIRMATION"
    assert not data[-1]["started"]
    assert not (tmp_path / "config/config.json").exists()
    assert (
        cli(tmp_path, env, "run", "--config", "unknown", code=2)[-1]["code"]
        == "INVALID_CONFIG"
    )
    with repo.execution("A"):
        result = cli(tmp_path, env, "run", "--config", "A", "--wait", code=4)
    assert len(result) == 1 and result[0]["code"] == "CONFIG_BUSY"


def test_updating_bundle_rejects_cli_before_interface_read(tmp_path, env):
    from app.core.config.locks import bundle_lock

    write_case(tmp_path, tasks=[builtin()])
    bundle = tmp_path / "bundle A"
    with bundle_lock(bundle, update=True):
        (bundle / "interface.json").unlink()
        result = cli(tmp_path, env, "run", "--config", "A", code=4)
        assert result[-1]["code"] == "BUNDLE_BUSY"
        assert not result[-1]["started"]
    write_case(tmp_path, tasks=[builtin()])
    assert cli(tmp_path, env, "run", "--config", "A")[-1]["started"]


def test_malformed_task_is_rejected_without_rewriting_the_file(tmp_path, env):
    repo = write_case(tmp_path)
    path = repo.config_path("A")
    malformed = b'{"item_id":"A","tasks":[null]}'
    path.write_bytes(malformed)
    for args in (("config", "list"), ("run", "--config", "A")):
        assert cli(tmp_path, env, *args, code=2)[-1]["code"] == "INVALID_CONFIG"
        assert path.read_bytes() == malformed


def test_cli_rejects_multiple_targets_and_does_not_accept_editor_commands(
    tmp_path, env
):
    for args in [
        ("run", "--config", "A", "--config", "B"),
        ("config", "create"),
        ("plan",),
        ("run", "--config", "../invalid"),
    ]:
        assert cli(tmp_path, env, *args, code=2) == []


def test_second_cli_busy_different_configuration_continues_and_stop_releases(
    tmp_path, env
):
    repo = write_case(tmp_path, tasks=[wait(45)])
    write_case(tmp_path, "B", tasks=[builtin()])
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    with subprocess.Popen(
        command(tmp_path, "run", "--config", "A"),
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        **kwargs,
    ) as running:
        try:
            assert running.stdout is not None
            assert running.stderr is not None
            for line in running.stdout:
                if json.loads(line).get("kind") == "task_started":
                    break
            else:
                pytest.fail(running.stderr.read())
            busy = cli(tmp_path, env, "run", "--config", "A", "--task", "W", code=4)
            assert busy[-1]["code"] == "CONFIG_BUSY"
            assert (
                cli(tmp_path, env, "run", "--config", "B")[-1]["outcome"] == "succeeded"
            )
            running.send_signal(
                signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT
            )
            output, err = running.communicate(timeout=7)
            assert running.returncode == 130, (output, err)
            assert json.loads(output.splitlines()[-1])["outcome"] == "cancelled"
        finally:
            if running.poll() is None:
                running.kill()
    with repo.execution("A"):
        pass


@pytest.mark.skipif(sys.platform != "win32", reason="Windows std handles")
def test_windowed_cli_preserves_redirects_and_routes_dll_diagnostics_to_stderr(
    tmp_path,
):
    source = """
import os, sys, ctypes
from ctypes import wintypes
from app.utils.console import _windows_streams, machine_output
_windows_streams(attach=True)
kernel = ctypes.WinDLL('kernel32')
kernel.GetStdHandle.restype = wintypes.HANDLE
kernel.WriteFile.argtypes = (wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD,
                            ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID)
with machine_output() as out:
    print('{"type":"result"}', file=out)
    os.write(1,b'from-crt')
    n = wintypes.DWORD()
    assert kernel.WriteFile(kernel.GetStdHandle(-11), b'from-dll', 8, ctypes.byref(n), None)
"""
    child = subprocess.run(
        [sys.executable, "-c", source],
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        cwd=tmp_path,
        capture_output=True,
        timeout=15,
    )
    assert child.returncode == 0, child.stderr
    assert json.loads(child.stdout) == {"type": "result"}
    assert child.stderr == b"from-crtfrom-dll"
