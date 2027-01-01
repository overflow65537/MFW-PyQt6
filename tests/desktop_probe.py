"""Measure the same disposable, offline desktop before and after a UI change.

python tests/desktop_probe.py build/probe --samples 5 [--large] [--scale 1.5]
python tests/desktop_probe.py build/zh --images-only --language zh_CN --matrix [--long-labels]
python tests/desktop_probe.py build/lifetime --cycles 50
python tests/desktop_probe.py build/visual --visual --images-only --language zh_CN
python tests/desktop_probe.py build/times --timeline --samples 5
python tests/desktop_probe.py build/windows --native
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
from contextlib import nullcontext
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch


def scenario(root, large, *, preview=False, matrix=False, long_labels=False):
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
    label = "很长的活动名称・イベント名・A very long option name " * 5
    if long_labels:
        spec["task"][0]["label"] = label + "Daily"
        options["flag1"]["label"] = label + "Switch"
    repo = None
    for key in "AB":
        tasks = [
            TaskItem(
                "Daily", f"T{i}", True, {"old": False, "mode": {"value": "visible"}}
            )
            for i in range(60 if large else 3)
        ]
        repo = write_case(
            root, key, tasks=tasks, trusted=preview or key == "A", interface=spec
        )
        if long_labels:
            config = repo.load_config(key)
            config["name"] = f"{key} {label}配置"
            repo.save_config(key, config)
    assert repo is not None
    data = repo.load_main_config()
    data["curr_config_id"] = "A"
    repo.save_main_config(data)
    settings = root / "config/config.json"
    data = json.loads(settings.read_text(encoding="utf8"))
    data.update(
        {
            "Update": {"auto_update": False},
            "MainWindow": {"MicaEnabled": False},  # no DWM backdrop in offscreen Qt
            "Compatibility": {
                "multi_instance_enabled": True,
                "multi_resource_adaptation": matrix,
            },
            "Task": {"monitor_auto_start": not preview, "monitor_capture_fps": 5},
            "Privacy": {"telemetry_enabled": False},
            "General": {"special_task_tutorial_shown": True},
        }
    )
    settings.write_text(json.dumps(data), encoding="utf8")
    return repo


def sample(args):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import gc
    from types import SimpleNamespace

    import psutil
    import qasync
    from core_case import fake_native
    from PySide6.QtCore import SIGNAL, QAbstractAnimation, QTimer
    from PySide6.QtWidgets import QApplication

    native = getattr(args, "native", False)
    repo = scenario(
        Path.cwd(),
        args.large,
        preview=args.cycles > 1 or native,
        matrix=args.matrix,
        long_labels=args.long_labels,
    )
    app = QApplication([])
    if args.static:
        from app.widget.motion import preferences

        preferences().set_static(True)
    window_context = nullcontext()
    if native:
        from desktop_native import native_window

        window_context = native_window(app)
    elif sys.platform == "win32":
        # Offscreen Qt on Windows has no system fonts by default.
        from PySide6.QtGui import QFont, QFontDatabase

        for font in (
            "segoeui.ttf",
            "seguisb.ttf",
            "msyh.ttc",
            "msyhbd.ttc",
            "msgothic.ttc",
        ):
            QFontDatabase.addApplicationFont(
                str(Path(os.environ["WINDIR"]) / "Fonts" / font)
            )
        app.setFont(QFont("Microsoft YaHei UI", 10))
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    from qfluentwidgets import NavigationBarPushButton, Theme, setTheme

    from app.common.config import Language, cfg
    from app.common.translations import install_translations
    from app.utils.hotkey_manager import GlobalHotkeyManager
    from app.view.main_window.assembly import create_window, dispose_window
    from app.view.task_interface.components.list_widget import TaskDragListWidget

    languages = {
        "en_US": Language.ENGLISH,
        "zh_CN": Language.CHINESE_SIMPLIFIED,
        "zh_TW": Language.CHINESE_TRADITIONAL,
        "ja_JP": Language.JAPANESE,
    }
    cfg.set(cfg.language, languages[args.language], save=False)
    install_translations(app, languages[args.language])
    process = psutil.Process()
    counts = Counter()
    results = {}
    save = repo._save_json

    def track(path, data):
        counts[path.name] += 1
        return save(path, data)

    async def snapshot(page, theme, width):
        from qfluentwidgets import qconfig

        if not args.visual or qconfig.theme != theme:
            setTheme(theme)
        # Exercise the actual minimum, without overriding production constraints.
        window.resize(max(width, window.minimumWidth()), 760)
        window.routes.open(page)
        await asyncio.sleep(0.55)
        assert window.stackedWidget.currentWidget() is page
        name = f"{type(page).__name__}-{theme.name}-{window.width()}"
        if args.visual:
            from desktop_visual import save_layout

            save_layout(window, page, args.output, name)
        else:
            assert window.grab().save(str(args.output / f"{name}.png"))

    async def ready():
        await asyncio.sleep(0)
        async with asyncio.timeout(20):
            while not rows.count() or rows._loading_tasks or not rows.rows.current:
                await asyncio.sleep(0.005)
        await asyncio.sleep(0)

    async def preview_cycle():
        monitor = window.pages.monitor
        window.routes.open(monitor)
        controls = monitor.controls
        async with asyncio.timeout(12):
            while controls.busy:
                await asyncio.sleep(0.01)
            monitor.monitor_control_button.click()
            while not monitor.frame or controls.busy:
                await asyncio.sleep(0.01)
            assert contexts[coordinator.runtime.config_id].monitoring
            monitor.monitor_control_button.click()
            while controls.running or controls.busy:
                await asyncio.sleep(0.01)
        assert not any(ctx.monitoring for ctx in contexts.values())
        window.routes.open(window.pages.tasks)
        await asyncio.sleep(0.35)

    def sample_resources():
        gc.collect()
        animations = window.findChildren(QAbstractAnimation)
        active = [
            a for a in animations if a.state() == QAbstractAnimation.State.Running
        ]
        return {
            "animations": len(animations),
            "active_animations": dict(Counter(type(a).__name__ for a in active)),
            "archive_filters": int(
                getattr(
                    window.pages.tasks.log_output_widget,
                    "_user_event_filter_installed",
                    False,
                )
            ),
            "timers": sum(t.isActive() for t in window.findChildren(QTimer)),
            "widgets": len(app.allWidgets()),
            "tasks": len(asyncio.all_tasks()),
            "preview_subscriptions": sum(
                len(ctx._subscriptions) for ctx in contexts.values()
            ),
            "log_receivers": {
                k: ctx.logs.receivers(SIGNAL("entry_added(PyObject)"))
                for k, ctx in contexts.items()
            },
            "runtime_receivers": coordinator.view_signals.receivers(
                SIGNAL("active_runtime_changed(QString)")
            ),
            "rss_mib": round(process.memory_info().rss / 2**20, 2),
        }

    def stamp(name, since):
        results[name] = round((perf_counter() - since) * 1000, 2)

    async def measure():
        try:
            c = coordinator
            await ready()
            stamp("interactive", started)
            results["initial_writes"] = dict(counts)
            if native:
                from desktop_native import exercise

                results.update(await exercise(app, window, rows))
                return
            if args.images:
                if not args.visual:
                    await snapshot(window.pages.home, Theme.LIGHT, 1280)
                buttons = window.navigationInterface.findChildren(
                    NavigationBarPushButton
                )
                assert buttons
                for button in buttons:
                    label = button.text()
                    assert (
                        button.fontMetrics().horizontalAdvance(label) <= button.width()
                    ), label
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
                if args.visual:
                    from desktop_visual import capture_variants

                    await capture_variants(window, args.output, snapshot)
                else:
                    for theme, width in [(Theme.LIGHT, 1280), (Theme.DARK, 960)]:
                        await snapshot(window.pages.tasks, theme, width)
                    await snapshot(window.pages.settings, Theme.DARK, 960)
                if args.matrix:
                    if not args.visual:
                        await snapshot(window.pages.schedule, Theme.LIGHT, 960)
                    listing = window.pages.schedule.listing.schedule_table
                    assert listing.rowCount() == 1
                    assert listing.horizontalScrollBar().maximum() == 0
                    if args.long_labels:
                        assert window.pages.schedule.form.config_selector.toolTip()
                    if not args.visual:
                        await snapshot(window.pages.bundles, Theme.LIGHT, 1280)
                        await snapshot(window.pages.monitor, Theme.DARK, 960)
                        await snapshot(window.pages.test, Theme.DARK, 1280)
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
            movable = [i for i, row in enumerate(visible) if not row.is_base_task()]
            a, b = movable[-2:]
            visible[a], visible[b] = visible[b], visible[a]
            start = perf_counter()
            assert rows.rows.reorder([t.item_id for t in visible])
            stamp("reorder", start)
            start = perf_counter()
            for i in range(100):
                c.runtime.logs.append("INFO", f"Log entry {i}")
            await asyncio.sleep(0)
            stamp("logs", start)
            cycles = []
            if args.cycles > 1:
                contexts.update((key, c.get_runtime_context(key)) for key in "AB")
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
                    await preview_cycle()
                    state = sample_resources()
                    active = state["log_receivers"][target]
                    assert active and sum(state["log_receivers"].values()) == active
                    cycles.append(state)
            if cycles:
                await asyncio.sleep(4.0)  # transient InfoBars and page animations
                results["settled"] = sample_resources()
                assert results["settled"]["preview_subscriptions"] == 0
                assert not results["settled"]["archive_filters"]
            results["cycles"] = cycles
            if args.timeline and not args.images:
                from desktop_visual import measure_interaction

                results.update(await measure_interaction(window, rows, c.select_config))

        finally:
            window.close()

    def test_schedules():
        if not args.matrix:
            return []
        from datetime import datetime

        from app.desktop.schedule_service import ScheduleEntry

        return [
            ScheduleEntry(
                entry_id="schedule-A",
                config_id="A",
                name="A",
                enabled=True,
                schedule_type="daily",
                params={"hour": 8, "minute": 30},
                created_at=datetime(2030, 1, 1),  # noqa: DTZ001 - local time
                force_start=False,
                reuse_existing=True,
            )
        ]

    from requests import Timeout

    with (
        patch.object(GlobalHotkeyManager, "setup"),
        patch(
            "app.desktop.schedule_service.get_system_scheduler_backend",
            return_value=SimpleNamespace(
                supports_disabled=True,
                is_supported=True,
                list_all_entries=test_schedules,
            ),
        ),
        patch("app.update.transport.requests.get", side_effect=Timeout()),
        patch("app.core.core.MaaFW", side_effect=lambda *a, **k: fake_native()),
        patch.object(type(repo), "_save_json", staticmethod(track)),
        window_context,
        loop,
    ):
        started = perf_counter()
        from app.desktop.app_command_dispatcher import AppCommandDispatcher

        dispatcher = AppCommandDispatcher(loop)
        window = create_window(
            loop,
            dispatcher,
            SimpleNamespace(direct_run=False, config_id=None, enable_dev=args.matrix),
        )
        coordinator = window.service_coordinator
        contexts = {}
        task_list = window.findChild(TaskDragListWidget)
        assert task_list is not None
        rows = task_list
        window.show()
        app.aboutToQuit.connect(loop.stop)
        task = loop.create_task(measure())
        loop.run_forever()
        task.result()
        loop.run_until_complete(window.finish_shutdown())
        loop.run_until_complete(dispatcher.close())
    dispose_window(window)
    if contexts:
        assert not any(
            ctx.monitoring or ctx._subscriptions for ctx in contexts.values()
        )
        results["disposed_log_receivers"] = {
            k: ctx.logs.receivers(SIGNAL("entry_added(PyObject)"))
            for k, ctx in contexts.items()
        }
        assert not any(results["disposed_log_receivers"].values())
    print("RESULT", json.dumps(results), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--scale", default="1")
    parser.add_argument("--large", action="store_true")
    parser.add_argument("--long-labels", action="store_true")
    parser.add_argument("--cycles", type=int, default=1)
    parser.add_argument("--child", action="store_true")
    parser.add_argument("--images", action="store_true")
    parser.add_argument("--images-only", action="store_true")
    parser.add_argument("--matrix", action="store_true")
    parser.add_argument("--visual", action="store_true")
    parser.add_argument("--timeline", action="store_true")
    parser.add_argument("--static", action="store_true")
    parser.add_argument(
        "--native",
        action="store_true",
        help="Use a transparent, non-interactive Windows surface",
    )
    parser.add_argument(
        "--language", choices=["en_US", "zh_CN", "zh_TW", "ja_JP"], default="en_US"
    )
    args = parser.parse_args()
    if args.timeline and args.cycles != 1:
        parser.error("--timeline requires a single switch cycle")
    if args.native and (sys.platform != "win32" or args.timeline or args.cycles != 1):
        parser.error(
            "--native requires Windows and runs separately from --timeline and --cycles"
        )
    if args.child:
        return sample(args)
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    results = []
    for i in range(1 if args.images_only or args.native else args.samples + 1):
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            str(args.output),
            "--child",
            "--language",
            args.language,
            "--cycles",
            str(args.cycles if i else 1),
        ]
        if args.native:
            cmd.extend(["--native", "--matrix"])
        elif not i:
            cmd.append("--images")
            if args.matrix or args.visual:
                cmd.append("--matrix")
            if args.visual:
                cmd.append("--visual")
        elif args.timeline:
            cmd.append("--timeline")
        if args.static:
            cmd.append("--static")
        if args.large:
            cmd.append("--large")
        if args.long_labels:
            cmd.append("--long-labels")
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
                    "QT_QPA_PLATFORM": "windows" if args.native else "offscreen",
                    "QT_SCALE_FACTOR": args.scale,
                    "PYTHONUTF8": "1",
                },
                timeout=90 + args.cycles * 10,
            )
        if run.returncode or "RESULT " not in run.stdout:
            raise RuntimeError(
                f"Desktop probe sample {i} exited with {run.returncode}\n"
                f"{run.stdout[-2000:]}\n{run.stderr[-4000:]}"
            )
        if args.native:
            result = json.loads(run.stdout.split("RESULT ")[-1].splitlines()[0])
            (args.output / "native.json").write_text(
                json.dumps(result, indent=2), encoding="utf8"
            )
            print({k: v["p95"] for k, v in result["timing"].items()})
            return
        if i:
            results.append(json.loads(run.stdout.split("RESULT ")[-1].splitlines()[0]))
    if args.images_only:
        return
    stats = {
        k: median(s[k] for s in results)
        for k in ("interactive", "switch", "form", "reorder", "logs")
    }
    if args.timeline:
        for key in (
            "switch_request",
            "first_rows",
            "all_rows",
            "switch_paint",
            "form_request",
            "form_input",
            "form_paint",
            "form_settled",
            "all_fields",
            "target_paint",
            "field_paint",
        ):
            values = [s[key] for s in results if s[key] is not None]
            stats[key] = median(values) if values else None
    print(stats)
    (args.output / "measurements.json").write_text(
        json.dumps({"median_ms": stats, "samples": results}, indent=2), encoding="utf8"
    )


if __name__ == "__main__":
    main()
