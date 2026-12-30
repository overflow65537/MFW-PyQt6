<!-- markdownlint-disable MD033 MD041 -->

<div align="center">

# MFW-ChainFlow Assistant

**[简体中文](./README.md) | [English](./README-en.md)**

Cross-platform GUI built with **[PySide6](https://doc.qt.io/qtforpython-6)** and **[MaaFramework](https://github.com/MaaXYZ/MaaFramework)**, fully supporting interface v2 for orchestrating, running, and extending automation flows out of the box.
</div>

<p align="center">
  <img alt="license" src="https://img.shields.io/github/license/overflow65537/MFW-PyQt6">
  <img alt="Python" src="https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white">
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-blueviolet">
  <img alt="commit" src="https://img.shields.io/github/commit-activity/m/overflow65537/MFW-PyQt6">
</p>

## Table of Contents

- [Overview](#overview)
- [Highlights](#highlights)
- [Run Rules](#run-rules)
- [Development Guide](#development-guide)
- [Common CLI Parameters](#common-cli-parameters)
- [External Notifications](#external-notifications)
- [Scheduling](#scheduling)
- [Hot Update](#hot-update)
- [Dynamic Custom Actions/Recognizers](#dynamic-custom-actionsrecognizers)
- [GitHub Action Build](#github-action-build)
- [License](#license)
- [Acknowledgments](#acknowledgments)

## Overview

MFW-ChainFlow Assistant provides a ready-to-use visual orchestrator for MaaFramework users, covering configuration management, task scheduling, notifications, and custom extensions to reduce automation development and ops costs.

## Highlights

- Full support for [interface v2](https://github.com/MaaXYZ/MaaFramework/blob/main/docs/zh_cn/3.3-ProjectInterfaceV2%E5%8D%8F%E8%AE%AE.md) v2.12.0
- Cross-platform: Windows / Linux / macOS
- Parameterized launch: specify config ID and auto-run tasks
- External notifications: DingTalk, Lark/Feishu, SMTP, WxPusher, WeCom bot, Gotify
- Built-in scheduler: once / daily / weekly / monthly with queue or force run
- Dynamic custom actions and recognizers, with Agent support for tailored flows
- Each embedded Agent runs its original Python script in a separate process using the MFW runtime.
- Run rules: limit successful runs per period, or allow / block runs within a daily, weekly, or monthly time window
- Hot update: automatically enabled when `update_flag` in `CFA_setting.json` matches between resource repo and local, faster and no restart required

## Run Rules

- Enable the rule in the task's **Run Rules** page, then choose **Period quota** or **Time window**. The page explains the rule and the current decision in plain language.
- A run rule only decides whether a task is allowed to run when it is triggered. It never starts a task by itself; use the Schedule page for timed launches.
- `interface.json` tasks still use the `speedrun` block to preset rules (schema v2). Legacy configs migrate automatically. See [docs/run_rules.md](docs/run_rules.md) for fields, examples, and the migration table (Chinese).

## Development Guide

- Development environment, run/debug, testing, i18n workflow, and packaging steps: [docs/development.md](docs/development.md).

## Common CLI Parameters

### Headless execution

Use `--cli` as the first argument. For source builds install `python -m pip install -r requirements-core.txt` and replace `MFW.exe` with `python main.py`.

```powershell
.\MFW.exe --cli config list
.\MFW.exe --cli run --config c_xxx
.\MFW.exe --cli run --config c_xxx --task t_xxx --wait
```

Each run uses one existing configuration. Pass a task ID to select a single task. Ctrl+C requests a graceful stop. In an interactive console `--wait` waits for a key after cleanup and unlock. PowerShell can wait for a windowed executable with `.\MFW.exe --cli run --config c_xxx | Out-Host`. Check `$LASTEXITCODE` afterwards.

The CLI writes UTF-8 JSON events and a final result on separate stdout lines. Prompts and diagnostics go to stderr. It uses local resources and skips notification delivery and desktop post-run actions. Exit codes are 0 for success or all skipped, 1 for failure, 2 for invalid input, 3 for missing or denied trust, 4 for conflicts, and 130 for cancellation.

### Desktop startup

Place MFW flags before the `--` separator. Arguments after the separator go to Qt.

- `--config-id <ID>`: start with the specified config ID (`--config-id=<ID>` also works)
- `--direct-run`: run tasks immediately after launch
- `--force-restart`: restart the desktop instance in the same directory
- `--reuse-existing`: prefer an already-running instance; this flag alone does not run tasks, and execution requires `--direct-run` (skip if that instance is busy; when also combined with `--force-restart`, stop the current task then run without closing the process)
- `--dev`: enable developer test page

Examples:

- `MFW.exe --direct-run --force-restart --config-id c_xxx`
- `MFW.exe --direct-run --reuse-existing --config-id c_xxx`

## External Notifications

Supports DingTalk, Lark/Feishu, SMTP, WxPusher, WeCom bot, and Gotify; enable as needed in your configuration.

## Scheduling

Run saved configurations on once / daily / weekly / monthly cadence. Choose force start or queued execution; toggle or delete schedules directly in the list.

## Hot Update

Place `CFA_setting.json` at the resource bundle root. When the `update_flag` field matches between local and the remote repository, hot update mode is enabled—faster and requires no restart.

```json
{
  "update_flag": "1",
  "embedded": false
}
```

| Field | Required | Description |
| --- | --- | --- |
| `update_flag` | Yes | Hot-update identifier; enabled when local and remote values match |
| `embedded` | No | Agent embedded mode switch; see [Embedded Agent](#embedded-agent) below |

> Legacy compatibility: if `CFA_setting.json` is absent, falls back to `update_flag.txt` (`update_flag` only, no `embedded`).

## Dynamic Custom Actions/Recognizers

Refer to MaaFramework's [custom action/recognizer guide](https://github.com/MaaXYZ/MaaFramework/blob/main/docs/zh_cn/1.1-%E5%BF%AB%E9%80%9F%E5%BC%80%E5%A7%8B.md#%E4%BD%BF%E7%94%A8-json-%E4%BD%8E%E4%BB%A3%E7%A0%81%E7%BC%96%E7%A8%8B%E4%BD%86%E5%AF%B9%E5%A4%8D%E6%9D%82%E4%BB%BB%E5%8A%A1%E4%BD%BF%E7%94%A8%E8%87%AA%E5%AE%9A%E4%B9%89%E9%80%BB%E8%BE%91):

Register actions or recognizers in the Agent entry script and reference their names in the pipeline. The following `agent/main.py` registers a `Check` action that always succeeds. An ordinary Agent may use its own interpreter with a compatible MaaFramework protocol. Embedded Agents use the Python environment packaged with MFW.

```python
import sys
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction

@AgentServer.custom_action("Check")
class Check(CustomAction):
    def run(self, context, argv):
        return True

if __name__ == "__main__":
    if not AgentServer.start_up(sys.argv[-1]):
        sys.exit(1)
    try:
        AgentServer.join()
    finally:
        AgentServer.shut_down()
```

### Embedded Agent

Enable `embedded` in an Agent entry or set `"embedded": true` in `CFA_setting.json`. Each embedded Agent runs in a new process launched by the same executable. Keep the original `AgentServer` decorators and startup code. MFW runs the script without changing it.

Example `CFA_setting.json`:

```json
{
  "update_flag": "1",
  "embedded": true
}
```

Keep the agent entry in `interface.json`, for example:

```json
{
  "agent": {
    "child_args": ["{PROJECT_DIR}/agent/main.py"]
  }
}
```

Agents have separate module state and connections. The controller's explicit `agent_embedded` setting takes precedence. For a mixed list, set `embedded` on individual entries. Bundle extra dependencies with MFW or use an external interpreter in ordinary Agent mode. If an older version modified the script, restore it by updating or reinstalling the resource package.

## GitHub Action Build

1. Replace `MaaXXX` with your project name in `deploy/install.yml`.
2. Commit and push to `.github/workflows` in your GitHub repo.
3. Push a new release/tag to trigger the automated build.

macOS is built with Nuitka `app-dist`. Keep the complete distribution together:

```text
MFW/
├── MFW.app/
├── MFWUpdater/
│   └── MFWUpdater
├── maafw/
├── interface.json
├── resource/
├── bundle/
└── config/
```

Move or extract the whole `MFW/` directory instead of moving only `MFW.app`. The app bundle remains read-only; resource hot updates write to external `resource/` / `bundle/`, while the standalone [`MFW-Updater`](https://github.com/overflow65537/MFW-Updater) (**MIT**) sidecar in `MFWUpdater/` replaces the complete app bundle after MFW exits.

## License

**MFW-PyQt6** is open source under **[AGPL-3.0 License](./LICENSE)**.

## Acknowledgments

### Open Source Projects

- **[PyQt-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets)**\
    A fluent design widgets library based on C++ Qt/PyQt/PySide.
- **[MaaFramework](https://github.com/MaaAssistantArknights/MaaFramework)**\
    An image-recognition-based automation framework.
- **[MirrorChyan](https://github.com/MirrorChyan/docs)**\
    Mirror-chan update service.
- **[AutoMAA](https://github.com/DLmaster361/AUTO_MAA)**\
    A MAA plugin for multi-account management and automation.

### Contributors

<a href="https://github.com/overflow65537/PYQT-MAA/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=overflow65537/PYQT-MAA" alt="Project contributors"/>
</a>
