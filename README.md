<!-- markdownlint-disable MD033 MD041 -->
<p align="center">
  <img alt="LOGO" src="app\assets\icons\logo.png" width="256" height="256" />
</p>
<div align="center">

# MFW-ChainFlow Assistant(链程助手)

**[简体中文](./README.md) | [English](./README-en.md)**

基于 **[PySide6](https://doc.qt.io/qtforpython-6)** 与 **[MaaFramework](https://github.com/MaaXYZ/MaaFramework)** 的跨平台 GUI，完整支持 interface v2 协议，开箱即用地编排、运行和扩展自动化流程。
</div>

<p align="center">
  <img alt="license" src="https://img.shields.io/github/license/overflow65537/MFW-PyQt6">
  <img alt="Python" src="https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white">
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-blueviolet">
  <img alt="commit" src="https://img.shields.io/github/commit-activity/m/overflow65537/MFW-PyQt6">
</p>

## 目录

- [简介](#简介)
- [功能亮点](#功能亮点)
- [运行规则](#运行规则)
- [开发文档](#开发文档)
- [常用命令行参数](#常用命令行参数)
- [外部通知](#外部通知)
- [计划任务](#计划任务)
- [热更新](#热更新)
- [动态加载自定义动作/识别器](#动态加载自定义动作识别器)
- [使用 GitHub Action 自动构建](#使用-github-action-自动构建)
- [许可证](#许可证)
- [致谢](#致谢)

## 简介

MFW-ChainFlow Assistant 旨在为 MaaFramework 用户提供开箱即用的可视化运行器，覆盖配置管理、任务调度、通知联动以及自定义扩展，降低自动化流程的开发和运维成本。

## 功能亮点

- 完整支持 [interface v2 协议](https://github.com/MaaXYZ/MaaFramework/blob/main/docs/zh_cn/3.3-ProjectInterfaceV2%E5%8D%8F%E8%AE%AE.md) v2.12.0
- 跨平台支持：Windows / Linux / macOS
- 可带参数启动：指定配置 ID 与自动执行任务
- 外部通知：钉钉、飞书、SMTP、WxPusher、企业微信机器人、Gotify
- 内置计划任务：单次 / 每日 / 每周 / 每月，多策略执行
- 动态加载自定义动作与识别器的同时支持Agent，适配个性化流程
- 嵌入式 Agent 复用 MFW 自带的 Python 环境，每个条目独立运行原始脚本
- 运行规则：按周期限制成功运行次数，或限定每天 / 每周 / 每月的允许运行时段
- 热更新：资源仓库与本地 `CFA_setting.json` 的 `update_flag` 一致时自动启用，速度更快且无需重启

## 运行规则

- 在任务选项的「运行规则」页启用后，选择「周期限次」或「时段限制」；界面会实时用一句话说明当前规则与本次是否会运行。
- 运行规则只在任务被触发时决定是否放行，**不会定时启动任务**；需要定时启动请使用「计划任务」。
- `interface.json` 的任务节点下仍用 `speedrun` 块预置规则（schema v2），旧格式会自动迁移；字段、示例与迁移表见 [docs/run_rules.md](docs/run_rules.md)。

## 开发文档

- 开发环境、启动调试、测试、i18n 与打包流程见 [docs/development.md](docs/development.md)。

## 常用命令行参数

### 无界面运行

用 `--cli` 列出已有配置，或运行其中一个配置。请将它放在所有参数之前。源码版用 `python main.py` 替换 `MFW.exe`，仅运行 CLI 时安装 `python -m pip install -r requirements-core.txt` 即可。

```powershell
.\MFW.exe --cli config list
.\MFW.exe --cli run --config c_xxx
.\MFW.exe --cli run --config c_xxx --task t_xxx --wait
```

`--task` 接受任务 ID。`--wait` 在交互终端中等按键再退出，此时配置已解锁。Ctrl+C 请求停止并等待清理。Windows 的图形程序在某些 Shell 中会立即归还提示符，在 PowerShell 脚本里可用 `.\MFW.exe --cli run --config c_xxx | Out-Host` 等待结果，随后读取 `$LASTEXITCODE`。

默认输出 UTF-8 JSON。运行事件和最终结果各占一行，交互提示和诊断走标准错误。CLI 使用本地资源，跳过外部通知投递和桌面完成后操作。详见[执行约定与退出码](docs/core.md)。

### 桌面启动

下面的开关写在分隔符 `--` 之前，之后的参数仅传给 Qt。

- `--config-id <ID>`：使用指定配置 ID 启动（可用 `--config-id=<ID>`）
- `--direct-run`：启动后直接运行任务
- `--force-restart`：强制启动，只重启同目录的桌面实例
- `--reuse-existing`：优先复用已有实例；单独使用不会运行任务，只有同时指定 `--direct-run` 才会执行（已有实例忙时跳过；再与 `--force-restart` 同时使用时先停止当前任务再运行，不关闭进程）
- `--dev`：启用调试模式（显示测试页）

示例：

- `MFW.exe --direct-run --force-restart --config-id c_xxx`
- `MFW.exe --direct-run --reuse-existing --config-id c_xxx`

## 外部通知

当前支持：钉钉、飞书、SMTP、WxPusher、企业微信机器人、Gotify，可按需在配置中启用。

## 计划任务

支持单次、每日、每周、每月的定时运行，可选择强制启动或按队列执行，列表中可直接启用/禁用或删除计划。

## 热更新

在资源包根目录放置 `CFA_setting.json`，当本地与远端仓库中的 `update_flag` 字段一致时，会启用热更新模式，速度更快并且无需重启。

```json
{
  "update_flag": "1",
  "embedded": false
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `update_flag` | 是 | 热更新标识；本地与远端一致时启用热更新 |
| `embedded` | 否 | Agent 内置模式开关，见下方 [嵌入式 Agent](#嵌入式-agent) |

> 兼容旧版：若不存在 `CFA_setting.json`，会回退读取 `update_flag.txt`（仅提供 `update_flag`，不含 `embedded`）。

## 动态加载自定义动作/识别器

参考 MaaFramework 的[自定义动作/识别器说明](https://github.com/MaaXYZ/MaaFramework/blob/main/docs/zh_cn/1.1-%E5%BF%AB%E9%80%9F%E5%BC%80%E5%A7%8B.md#%E4%BD%BF%E7%94%A8-json-%E4%BD%8E%E4%BB%A3%E7%A0%81%E7%BC%96%E7%A8%8B%E4%BD%86%E5%AF%B9%E5%A4%8D%E6%9D%82%E4%BB%BB%E5%8A%A1%E4%BD%BF%E7%94%A8%E8%87%AA%E5%AE%9A%E4%B9%89%E9%80%BB%E8%BE%91)：

在 Agent 入口中注册动作或识别器，Pipeline 通过注册名引用。下面的 `agent/main.py` 注册了一个总是返回成功的 `Check` 动作。普通 Agent 可以使用自己的解释器，需要和客户端的 MaaFramework 通信协议兼容。内置模式使用 MFW 的 Python 环境，第三方依赖需随 MFW 打包。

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

### 嵌入式 Agent

在 `CFA_setting.json` 中设置 `"embedded": true`，或在 `interface.json` 的 Agent 条目中启用 `embedded`。发布版由同一可执行文件启动独立子进程，直接运行项目的 Python 入口。项目保留原有 `AgentServer` 装饰器和启动逻辑，文件内容不变。

示例 `CFA_setting.json`：

```json
{
  "update_flag": "1",
  "embedded": true
}
```

`interface.json` 中仍需保留 agent 入口配置，例如：

```json
{
  "agent": {
    "child_args": ["{PROJECT_DIR}/agent/main.py"]
  }
}
```

每个条目持有各自的连接和模块状态。控制器中显式保存的 `agent_embedded` 设置优先。多个条目混用时，可在每个条目中明确设置 `embedded`。脚本依赖需随 MFW 打包，也可指定普通 Agent 使用自己的解释器。如果旧版曾改写脚本，请通过正常资源更新或重新安装恢复原始文件。详见 [Agent 运行说明](docs/core.md#agent)。

## 使用 GitHub Action 自动构建

0. 注意:此方案只适用于使用maafw模板构建的项目
1. 将 `deploy/install.yml` 中的 `MaaXXX` 替换为你的项目名。
2. 提交并推送到 GitHub 仓库的 `.github/workflows` 目录。
3. 推送新版本后，GitHub Action 会自动构建发布。

## 自行打包

1. 根据自身需求下载对应系统和架构的项目资产
2. 将 `interface.json`、资源目录等代码或描述文件放入发行根
3. 运行

macOS 发行物使用 Nuitka `app-dist`，目录结构如下：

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

请整体移动、解压或更新 `MFW/` 目录，不要只移动 `MFW.app`。应用包保持只读，资源热更新写入外置 `resource/` / `bundle/`；UI 全量更新由外置 [`MFW-Updater`](https://github.com/overflow65537/MFW-Updater)（**MIT**）独立仓库编译的 `MFWUpdater/` 在主程序退出后整包替换 `MFW.app`。

## 许可证

**MFW-PyQt6** 使用 **[AGPL-3.0 许可证](./LICENSE)** 开源。

## 致谢

### 开源项目

- [PyQt-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets)\
    A fluent design widgets library based on C++ Qt/PyQt/PySide. Make Qt Great Again.
- [MaaFramework](https://github.com/MaaAssistantArknights/MaaFramework)\
    基于图像识别的自动化黑盒测试框架。
- [MaaDebugger](https://github.com/MaaXYZ/MaaDebugger)\
    基于 MaaFramework 的调试器，用于查看和分析 MaaFramework 运行时的状态。
- [AutoMAA](https://github.com/DLmaster361/AUTO_MAA)\
    明日方舟 MAA 插件，多账号管理与自动化工具。

### 思路灵感

- [MFAAvalonia](https://github.com/SweetSmellFox/MFAAvalonia)\
    基于 Avalonia 的 MAAFramework 通用 GUI 项目 | A universal GUI project for MAAFramework based on Avalonia\
  **MFW-ChainFlow Assistant 参考了 MFAAvalonia 的布局,但未使用其任何源代码。**

- [MFWPH](https://github.com/TanyaShue/MFWPH)\
    基于 MaaFramework 的 UI 启动器，可加载与管理多种自动化资源脚本\
  **MFW-ChainFlow Assistant 参考了 MFWPH 的布局,但未使用其任何源代码。**

### 其他支持

- [MirrorChyan](https://github.com/MirrorChyan/docs)\
    Mirror酱更新服务\
  **MFW-ChainFlow Assistant 使用了 MirrorChyan 的更新服务。**

### 开发者

感谢所有为 **MFW-PyQt6** 做出贡献的开发者。

<a href="https://github.com/overflow65537/PYQT-MAA/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=overflow65537/PYQT-MAA&max=1000" alt="Contributors to MFW-PyQt6"/>
</a>

完整贡献者列表请参阅 [AUTHORS.md](./AUTHORS.md)。
