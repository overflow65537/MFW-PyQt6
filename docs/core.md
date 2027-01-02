# 运行一份配置

一份配置包含任务，任务包含选项。每个 `Core` 固定工作目录和配置 ID。桌面程序为需要运行或预览的配置创建各自的 Core。命令行每次运行一个配置，结束后交还退出码。两种入口都通过同一份运行计划、运行规则和设备会话执行任务。

## 命令行

在源码目录安装 `python -m pip install -r requirements-core.txt`。桌面环境仍使用 `requirements.txt`。以下示例使用 Python 3.12，Windows 发行版可将 `python main.py` 替换为 `.\MFW.exe`。

```shell
python main.py --cli config list
python main.py --cli run --config c_xxx
python main.py --cli run --config c_xxx --task t_xxx
python main.py --cli run --config c_xxx --wait
```

- `config list` 只读取安装目录下已有的配置，输出一个 JSON 数组。每项含 `config_id` 和 `name`。未创建配置时返回 `[]`。创建、修改配置和任务仍在桌面端完成。
- `run` 接受一个配置 ID。序列只运行可见且勾选的任务，按[运行规则](run_rules.md)判定时间和次数。`--task` 接受保存的任务 ID，单项仍检查勾选与可见性，跳过时间和次数限制且不计数。
- CLI 读取本地资源并执行配置中明确指定的预任务、内置任务和普通任务。首次使用资源需要用户信任。无人值守时，先在可交互终端或桌面上确认同一个资源包。CLI 不检查更新、不修复配置、不执行桌面完成后操作。
- Ctrl+C 请求停止。默认清理完成后退出。`--wait` 在交互终端等一个按键，等待时已输出结果并释放执行权。没有交互终端、未开始执行或配置被占用时直接返回。
- CLI 会输出 `notification_requested` 请求，跳过渠道投递和通知截图。脚本可自行消费此事件。Interface 遥测遵循同样的用户开关、运行环境限制和采样规则。

运行输出是 UTF-8 JSON Lines，每行一个对象。事件的 `type` 是 `event`，带 `config_id`、`run_id`、`seq`、`kind`、`task_id` 和 `data`。最终的 `result` 含任务结果、结束原因、保存和清理错误及退出码。读取脚本应等待进程结束并检查退出码，参数错误等诊断会写入标准错误。

| 退出码 | 含义 |
|---|---|
| 0 | 成功或全部跳过，且保存和清理成功 |
| 1 | 执行失败、保存失败或清理失败 |
| 2 | 参数、配置、资源或设备设置无效 |
| 3 | 需要确认、拒绝信任或答复超时 |
| 4 | 配置、设备或显式 Agent 标识被占用，或资源包正在热更新 |
| 130 | 已取消 |

资源更新后，配置中的任务可能在 PI 中找不到唯一的定义（`INVALID_TASK`），或缺少有效入口（`MISSING_ENTRY`）。这些任务按原顺序记为 `skipped`，其余任务继续执行。如果没有可执行的任务，程序会跳过预任务和设备连接。可执行任务的选项不符合 PI 定义时，整轮会在启动前返回 `INVALID_OPTION`。

普通任务失败后继续后续任务，整轮保留失败。致命错误立即结束。结算时已经收到停止的任务记为取消，已经结算的成功不撤回。先失败后取消的整轮保留失败，同时设置 `stop_requested`。全部跳过和成功在 `outcome` 中分别为 `skipped`、`succeeded`。

桌面端根据 `RunResult.completed_all_tasks` 区分任务列表是否跑完。手动停止时显示“任务流程已停止”，保留此前各项的失败记录。跑完后有任务失败时，日志和结束通知会列出失败数量和任务名。致命错误中断执行时显示“任务流程失败”。这些提示不改变命令行退出码和完成后操作的执行条件。

## 同一进程接入

```python
import asyncio
from pathlib import Path

from app.core.core import Core
from app.core.model import RunMode
from app.core.runner.executors import ExecutionPools


async def run_once(workdir: Path, config_id: str):
    def report(event):
        print(event.config_id, event.seq, event.kind)

    with ExecutionPools(parallelism=2) as pools:
        core = Core(config_id, workdir=workdir, pools=pools, on_event=report)
        try:
            return await core.run(RunMode())
        finally:
            await core.close()


result = asyncio.run(run_once(Path.cwd(), "c_xxx"))
print(result.outcome, result.code)
```

这个示例只会运行已经确认过的资源。需要交互时传入异步函数 `interact(request)`。用 `config_id`、`run_id`、`request_id` 核对请求，返回 `True` 同意、`False` 拒绝或 `None` 表示当前无法答复。普通事件回调是同步函数，在所属事件循环执行，耗时工作由宿主自行排队。最终结算以 `await core.run()` 返回的结果为准。

- 宿主共享事件循环和 `ExecutionPools`。长时间阻塞的 `post_task().wait()` 占任务线程，`post_stop()` 走独立的控制线程。MaaFW 的公开操作是同步函数。原生回调复制为数据后交还事件循环。
- `core.status()` 返回当前状态。延迟到达的停止命令用 `await core.stop(run_id)` 指定轮次。宿主应等待每个 Core 的 `close()` 后再关闭执行器。超时只能提示用户，原生调用仍在运行时需继续等待。
- 执行锁覆盖输入快照、信任确认、设备连接、任务、写回与清理。同目录的 GUI、定时任务和 CLI 争用同一配置时，后来者立即得到 `CONFIG_BUSY`。锁文件可以保留，进程退出后操作系统会释放锁。配置写入用单独的短锁，按任务 ID 和仍然有效的字段合并。
- 不同配置可以同时读取同一资源包。任务运行或手动预览期间，桌面端会拒绝覆盖该资源包。热更新开始后，新的运行或预览会收到 `BUNDLE_BUSY`，更新完成或回滚后可再次启动。
- 旧配置缺少任务 ID 时，CLI 返回 `INVALID_TASK_ID`，请先用桌面端打开一次该配置。桌面端会补齐并保存 ID，确保后续运行次数能写回对应任务。
- `build_plan` 接受配置和 Interface 快照，默认按预览处理口令。只有执行路径构造实际覆盖值。用 `RunMode(task_id=...)` 指定单项，或用 `RunMode(start_from=...)` 指定序列起点。

## 设备与预览

单次取图使用 `await core.capture()`。连续预览使用 `subscription = await core.monitor()`，循环中 `await subscription.next_frame()`，最后 `await subscription.close()`。多个订阅共享采集，只保留最新帧。自动预览使用 `monitor(connection_id=...)` 绑定已经就绪的连接，以免旧事件重新打开设备。手动订阅可以在任务结束后继续。无订阅时不运行预览循环。

帧包含连接 ID、帧号、采集时间和独立图像。宿主将显示坐标映射回实际图像后调用 `await core.click(frame.connection_id, x, y)`。过期连接、越界点击和运行中的控制请求会被拒绝。可识别的排他设备另有占用检查，不能仅凭配置 ID 判断设备是否相同。

## Agent

- 普通 Agent 使用项目的 `child_exec` 和 `child_args`。内置模式使用同一份 MFW 可执行文件的 `--agent-worker` 入口。源码版使用当前解释器。每个条目单独绑定 MaaFramework AgentClient，工作目录为该资源包，最后一个参数是进程间通信标识。
- 入口脚本目录在模块搜索路径首位，脚本按 `__main__` 执行。保留原有的 `AgentServer.start_up`、`join`、`shut_down` 和装饰器。脚本参数及 `PI_*` 环境变量按条目传递。内置入口支持 Python 脚本和前置的 `-u`、`-B`。依赖独立解释器参数、运行额外 Python 程序或额外第三方库的项目，可使用普通 Agent。
- 控制器保存的 `agent_embedded` 覆盖整个配置。多条目混用时，让各条目指定 `embedded`。列表中的显式设置优先于 `CFA_setting.json` 的默认值。单个条目沿用 CFA 同步行为。CLI 只在内存中应用该设置。
- 旧版改写过的入口可能丢失装饰器或导入不存在的对象。通过资源包正常更新或重新安装恢复原脚本。若日志报告缺失模块，在构建时加入所需依赖，或切换为拥有该依赖的独立解释器。

## 桌面宿主

`app/desktop` 维护当前选择、配置编辑、资源更新、计划任务、多实例、日志回放、Qt 信号、提醒和通知投递。每轮只消费一次完成结果。完成后动作使用本轮快照，先检查目标和占用，再按设置关闭目标、等待外部程序、接力或退出。手动停止、单项运行和保护期内不会触发这些动作。其他实例仍在使用目标时跳过冲突操作并记录原因。
