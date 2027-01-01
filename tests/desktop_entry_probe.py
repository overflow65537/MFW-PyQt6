"""Run the unmodified GUI entry, IPC and CLI together in a throwaway installation.

python tests/desktop_entry_probe.py [--upgrade-from OLD_SOURCE] [--executable RELEASE/MFW.exe]
Only built-in waits are used. No live device, actual user setup or credentials.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def setup(root):
    from core_case import write_case
    from test_cli import wait

    write_case(root, "A", tasks=[wait(90)], interface={"task": []})
    repo = write_case(root, "B", tasks=[wait(0)], interface={"task": []})
    settings = root / "config/config.json"
    data = json.loads(settings.read_text(encoding="utf8"))
    data.update(
        {
            "Update": {"auto_update": False},
            "Compatibility": {"multi_instance_enabled": True},
            "Privacy": {"telemetry_enabled": False},
            "General": {"special_task_tutorial_shown": True},
            "Task": {"monitor_auto_start": False},
            "MainWindow": {
                "MicaEnabled": False,
                "Language": "CHINESE_SIMPLIFIED",
                "LanguageAutoDetected": True,
            },
            "Shortcuts": {"start_task_shortcut": "", "stop_task_shortcut": ""},
        }
    )
    settings.write_text(json.dumps(data), encoding="utf8")
    return repo


def exercise(root, executable, upgrade_from=None):
    from PySide6.QtCore import QCoreApplication

    from app.utils.single_instance import SingleInstanceGuard

    app = QCoreApplication.instance() or QCoreApplication([])
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1"}
    repo = setup(root)

    def source_entry(source):
        shutil.copyfile(source / "main.py", root / "main.py")
        env["PYTHONPATH"] = str(source)
        return [sys.executable, str(root / "main.py")]

    def saved_tasks():
        result = {}
        for key in "AB":
            config = repo.get(key)
            (task,) = (task for task in config.tasks if task.item_id == "W")
            result[key] = (
                config.item_id,
                config.name,
                config.bundle,
                task.is_checked,
                task.builtin_key,
                task.task_option["duration"],
            )
        return result

    expected = saved_tasks()

    def wait_for(process, active, running):
        response = None
        end = time.monotonic() + 60
        while time.monotonic() < end:
            assert process.poll() is None, process.returncode
            response = guard.status()
            state = response.data
            if (
                state.get("ready")
                and state["active_config_id"] == active
                and state["running_config_ids"] == running
            ):
                return
            app.processEvents()
            time.sleep(0.1)
        raise AssertionError((active, running, response))

    def invoke(*args, code=0):
        result = subprocess.run(
            [*entry, *args],
            cwd=root,
            env=env,
            capture_output=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=40,
            encoding="utf8",
            errors="replace",
        )
        assert result.returncode == code, (
            args,
            result.returncode,
            result.stdout,
            result.stderr,
        )
        return result.stdout

    def run_gui(args, *, initial=False):
        with (root / "console.log").open("a", encoding="utf8") as output:
            process = subprocess.Popen(
                [*entry, *args],
                cwd=root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
            try:
                if initial:
                    wait_for(process, "A", [])
                elif "--direct-run" in args:
                    wait_for(process, "A", ["A"])
                    busy = invoke(
                        "--cli", "run", "--config", "A", "--task", "W", code=4
                    )
                    assert json.loads(busy.splitlines()[-1])["code"] == "CONFIG_BUSY"
                    result = invoke("--cli", "run", "--config", "B", "--task", "W")
                    assert json.loads(result.splitlines()[-1])["outcome"] == "succeeded"
                    assert guard.stop("A").succeeded
                    wait_for(process, "A", [])
                    invoke("--reuse-existing", "--config-id=B")
                if not initial:
                    wait_for(process, "B", [])
                assert guard.shutdown().succeeded
                assert process.wait(timeout=60) == 0
            finally:
                if process.poll() is None:
                    guard.shutdown()
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            assert repo.load_main_config()["curr_config_id"] == (
                "A" if initial else "B"
            )
            assert saved_tasks() == expected
            print(
                "Old desktop OK" if initial else "GUI, CLI and IPC OK", args, flush=True
            )

    if upgrade_from:
        entry = source_entry(upgrade_from.resolve(strict=True))
        guard = SingleInstanceGuard(entry[-1])
        run_gui(["--config-id=A"], initial=True)
        # Only discard the temporary entry script. Keep the exact configuration
        # and user data persisted by the original application for the next launch.
        (root / "main.py").unlink()

    if executable:
        package = executable.parent
        if executable.name != "MFW.exe" or (package / "config").exists():
            raise ValueError("Provide a clean Windows release directory")
        shutil.copytree(package, root, dirs_exist_ok=True)
        entry = [str(root / executable.name)]
        env.pop("PYTHONPATH", None)
    else:
        entry = source_entry(ROOT)
    guard = SingleInstanceGuard(entry[-1])
    run_gui(["--config-id=A", "--direct-run"])
    run_gui(["--dev"])
    logs = (root / "debug/gui.log").read_text(encoding="utf8")
    assert "i18n.zh_CN.qm" in logs
    if executable:
        assert ":/i18n/i18n.zh_CN.qm" in logs
    assert not (root / "debug/crash.log").stat().st_size
    assert "Traceback (most recent call last)" not in logs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", type=Path)
    parser.add_argument(
        "--upgrade-from", type=Path, help="trusted baseline source tree"
    )
    args = parser.parse_args()
    exe = args.executable.resolve(strict=True) if args.executable else None
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory(prefix="mfw-entry-") as tmp:
        root = Path(tmp).resolve()
        try:
            exercise(root, exe, args.upgrade_from)
        except BaseException:
            for filename in ("console.log", "debug/gui.log", "debug/crash.log"):
                path = root / filename
                if path.is_file():
                    print(path.read_text(encoding="utf8", errors="replace")[-2500:])
            raise


if __name__ == "__main__":
    main()
