"""Measure the same disposable, offline desktop before and after a UI change.

python tests/desktop_probe.py build/probe --samples 5 [--large] [--scale 1.5]
Each sample is a fresh process. Timing includes event delivery, not drag animation.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch


def scenario(root, large):
    from core_case import write_case

    from app.core.item import TaskItem

    flags = [f"flag{i}" for i in range(30 if large else 2)]
    options = {
        name: {
            "type": "switch",
            "label": f"Option {i + 1}",
            "default_case": "Yes",
            "cases": [{"name": "No"}, {"name": "Yes"}],
        }
        for i, name in enumerate(flags)
    }
    options["mode"] = {
        "default_case": "visible",
        "cases": [{"name": "visible"}, {"name": "hidden", "option": ["flag0"]}],
    }
    spec = {
        "task": [{"name": "Daily", "entry": "Start", "option": ["mode", *flags[1:]]}],
        "option": options,
    }
    for key in "AB":
        tasks = [
            TaskItem(
                "Daily", f"T{i}", True, {"old": False, "mode": {"value": "visible"}}
            )
            for i in range(60 if large else 3)
        ]
        repo = write_case(root, key, tasks=tasks, trusted=key == "A", interface=spec)
    data = repo.load_main_config()
    data["curr_config_id"] = "A"
    repo.save_main_config(data)
    settings = root / "config/config.json"
    data = json.loads(settings.read_text(encoding="utf8"))
    data.update(
        {
            "Update": {"auto_update": False},
            "Compatibility": {"multi_instance_enabled": True},
            "Privacy": {"telemetry_enabled": False},
            "General": {"special_task_tutorial_shown": True},
        }
    )
    settings.write_text(json.dumps(data), encoding="utf8")
    return repo


def sample(args):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import qasync
    from core_case import fake_native
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    repo = scenario(Path.cwd(), args.large)
    app = QApplication([])
    if sys.platform == "win32":
        # Offscreen Qt on Windows has no system fonts by default.
        from PySide6.QtGui import QFont, QFontDatabase

        for font in ("segoeui.ttf", "seguisb.ttf", "msyh.ttc", "msyhbd.ttc"):
            QFontDatabase.addApplicationFont(
                str(Path(os.environ["WINDIR"]) / "Fonts" / font)
            )
        app.setFont(QFont("Microsoft YaHei UI", 10))
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    from qfluentwidgets import Theme, setTheme

    from app.utils.hotkey_manager import GlobalHotkeyManager
    from types import SimpleNamespace
    from app.view.main_window.assembly import create_window
    from app.view.task_interface.components.list_widget import TaskDragListWidget

    counts = Counter()
    results = {}
    save = repo._save_json

    def track(path, data):
        counts[path.name] += 1
        return save(path, data)

    async def snapshot(page, theme, width):
        setTheme(theme)
        window.resize(width, 760)
        window.routes.open(page)
        await asyncio.sleep(0.55)
        name = f"{type(page).__name__}-{theme.name}-{width}.png"
        assert window.grab().save(str(args.output / name))

    async def ready():
        await asyncio.sleep(0)
        async with asyncio.timeout(20):
            while not rows.count() or rows._loading_tasks or rows._pending_refresh:
                await asyncio.sleep(0.005)
        await asyncio.sleep(0)

    def stamp(name, since):
        results[name] = round((perf_counter() - since) * 1000, 2)

    async def measure():
        try:
            c = window.service_coordinator
            await ready()
            stamp("interactive", started)
            results["initial_writes"] = dict(counts)
            if args.images:
                await snapshot(window.pages.home, Theme.LIGHT, 1280)
            window.routes.open(window.pages.tasks)
            await asyncio.sleep(0.35)
            counts.clear()
            before = repo.load_config("A")
            start = perf_counter()
            rows.select_item("T0")
            await asyncio.sleep(0)
            assert c.options.current_task_id == "T0"
            stamp("form", start)
            results["fill_writes"] = dict(counts)
            after = repo.load_config("A")
            results["fill_diff"] = sorted(k for k in after if before.get(k) != after[k])
            before = after
            counts.clear()
            rows.setCurrentRow(-1)
            rows.select_item("T0")
            await asyncio.sleep(0)
            results["refill_writes"] = dict(counts)
            assert repo.load_config("A") == before
            if args.images:
                for theme, width in [(Theme.LIGHT, 1280), (Theme.DARK, 960)]:
                    await snapshot(window.pages.tasks, theme, width)
                await snapshot(window.pages.settings, Theme.DARK, 960)
                window.routes.open(window.pages.tasks)
                await asyncio.sleep(0.5)

            def changed(*_):
                counts["modified_signals"] += 1

            c.view_signals.task_modified.connect(changed)
            counts.clear()
            rows._task_widgets["T0"].checkbox.click()
            await asyncio.sleep(0.05)
            assert before != repo.load_config("A")
            results["toggle"] = dict(counts)
            c.view_signals.task_modified.disconnect(changed)
            visible = rows._collect_task_items()
            visible[-2:] = reversed(visible[-2:])
            start = perf_counter()
            assert rows.rows.reorder([t.item_id for t in visible])
            stamp("reorder", start)
            start = perf_counter()
            for i in range(100):
                c.runtime.logs.append("INFO", f"Log entry {i}")
            await asyncio.sleep(0)
            stamp("logs", start)
            cycles = []
            for count in range(args.cycles):
                target = "BA"[count % 2]
                start = perf_counter()
                assert c.select_config(target)
                await ready()
                assert c.runtime.config_id == target
                if count == 0:
                    stamp("switch", start)
                if args.cycles > 1:
                    rows.select_item("T0")
                    window.routes.open(window.pages.monitor)
                    await asyncio.sleep(0)
                    window.routes.open(window.pages.tasks)
                    await asyncio.sleep(0.3)
                    cycles.append(
                        {
                            "timers": sum(
                                t.isActive() for t in window.findChildren(QTimer)
                            ),
                            "widgets": len(app.allWidgets()),
                            "tasks": len(asyncio.all_tasks()),
                        }
                    )
            results["cycles"] = cycles
            print("RESULT", json.dumps(results), flush=True)
        finally:
            window.close()

    with (
        patch.object(GlobalHotkeyManager, "setup"),
        patch.object(GlobalHotkeyManager, "reload", create=True),
        patch("app.utils.update.Update.check_update", return_value=False),
        patch("app.utils.update.Update.check_ui_update", return_value=False),
        patch("app.core.core.MaaFW", side_effect=lambda *a, **k: fake_native()),
        patch.object(type(repo), "_save_json", staticmethod(track)),
        loop,
    ):
        started = perf_counter()
        from app.desktop.app_command_dispatcher import AppCommandDispatcher
        dispatcher = AppCommandDispatcher(loop)
        window = create_window(loop,dispatcher,SimpleNamespace(direct_run=False, config_id=None, enable_dev=False))
        rows = window.findChild(TaskDragListWidget)
        window.show()
        app.aboutToQuit.connect(loop.stop)
        task = loop.create_task(measure())
        loop.run_forever()
        task.result()
        loop.run_until_complete(window.finish_shutdown())
        loop.run_until_complete(dispatcher.close())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--scale", default="1")
    parser.add_argument("--large", action="store_true")
    parser.add_argument("--cycles", type=int, default=1)
    parser.add_argument("--child", action="store_true")
    parser.add_argument("--images", action="store_true")
    args = parser.parse_args()
    if args.child:
        return sample(args)
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    results = []
    for i in range(args.samples + 1):
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            str(args.output),
            "--child",
            "--cycles",
            str(args.cycles if i else 1),
        ]
        if not i:
            cmd.append("--images")
        if args.large:
            cmd.append("--large")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = subprocess.run(
                cmd,
                cwd=tmp,
                check=False,
                capture_output=True,
                encoding="utf8",
                errors="replace",
                env={
                    **os.environ,
                    "QT_QPA_PLATFORM": "offscreen",
                    "QT_SCALE_FACTOR": args.scale,
                    "PYTHONUTF8": "1",
                },
                timeout=90 + args.cycles * 10,
            )
        if run.returncode or "RESULT " not in run.stdout:
            raise RuntimeError((run.stdout + run.stderr)[-4000:])
        if i:
            results.append(json.loads(run.stdout.split("RESULT ")[-1].splitlines()[0]))
    stats = {
        k: median(s[k] for s in results)
        for k in ("interactive", "switch", "form", "reorder", "logs")
    }
    print(stats)
    (args.output / "measurements.json").write_text(
        json.dumps({"median_ms": stats, "samples": results}, indent=2), encoding="utf8"
    )


if __name__ == "__main__":
    main()
