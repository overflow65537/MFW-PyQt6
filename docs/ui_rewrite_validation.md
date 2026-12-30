# 桌面 UI 迁移验收记录

对应[实施计划](ui_rewrite_plan.md)。测试在 Windows x64 上使用临时目录，不读写日常配置。页面测试使用 Qt 离屏窗口和模拟设备。进程级验证使用真实的 GUI、CLI、IPC 和内置等待任务。

[分阶段结果](#p1-至-p5-运行编辑与窗口) · [更新与迁移](#p6-更新与迁移) · [其他页面](#p7-其他页面) · [集成验收](#p8-集成验收) · [性能复测](#性能复测) · [已知问题与未测范围](#已知问题与未测范围)

## P0 基线

Windows x64、Python 3.12.15、PySide6 6.12.0、MaaFW 6.0.0，代码基线 `353baf3`。桌面全量 708 项与 27 个子测试通过。独立 CLI 环境 47 项通过。同版本虚拟环境位于本机工作区内时原生 AgentClient 初始化失败，移至用户目录后单独创建客户端和完整 CLI 测试都通过。没有改动原生库或跳过用例。

| 入口 | 基线选定目标的时点 | 清日志 | 导航和拒绝 |
| --- | --- | --- | --- |
| 任务页 | 点击时固定实例 | 获得执行权后清除 | 留在任务页。外部占用有提示，部分拒绝只有布尔值 |
| 单项、从此处开始 | 点击菜单时传任务 ID 或起点 ID | 否 | 留在任务页 |
| 首页 | 切页后排队的回调才取当前配置，有误跑风险 | 否 | 按偏好打开任务页，已运行时提示 |
| 快捷键 | 键盘回调调用协程工厂时 | 否 | 保持页面，异常记日志 |
| 启动参数 | 更新完成后交给命令分发器，有指定配置时沿用该 ID | 否 | 按偏好打开任务页，拒绝记日志 |
| IPC、计划任务 | 分发器执行时使用指定 ID，否则读取活动配置 | 否 | 无隐式切换。保留命令响应及强制重启策略 |
| 完成后操作 | 原任务清理后使用已保存的后续配置 ID | 获得执行权后清除 | 成功后激活目标，失败时提示 |

### 重现方法

在桌面测试环境中执行以下命令。每次先独立截取首页、任务页、设置页的浅色、深色与窄屏样例，计时进程不截图。截图与 JSON 保留在本地构建目录。窗口使用 Qt 离屏平台，系统标题栏、背景合成和全局键盘钩子需在原生窗口另验。

```powershell
python tests/desktop_probe.py build/probe/small --samples 5
python tests/desktop_probe.py build/probe/large --large --samples 5
python tests/desktop_probe.py build/probe/scaled --scale 1.5
python tests/desktop_probe.py build/probe/cycles --cycles 50
```

每份样例含 A、B 两套同名任务与独立资源，B 需要确认，包含旧项、新增项和未选分支。小样例每套 3 个普通任务、2 个开关，大样例 60 个普通任务、30 个开关。单位为毫秒，记录五个独立进程的中位数和范围。首次可交互从构造窗口到任务列表就绪，切换包含逐行渲染，表单含首次打开的运行规则补全。排序测量拖拽后顺序合并与持久化，不含鼠标移动和动画。日志连续追加 100 条并交还事件循环。

| 操作 | 基线小样例 | 基线大样例 |
| --- | --- | --- |
| 首次可交互 | 4155 (3901–5546) | 4867 (4575–5768) |
| 切换配置 | 242 (220–254) | 1638 (1598–1978) |
| 展开表单 | 11 (9–11) | 102 (100–129) |
| 调整顺序 | 6 (6–10) | 66 (64–70) |
| 追加日志 | 752 (656–769) | 865 (815–1172) |

两种样例中，启动补全写入一次 A.json，首次选择旧任务再写一次 tasks。单击勾选写入一次 A.json，产生一次 task_modified。重复选择、主题变化及正常回填应保持已保存内容不变。

P0 在旧版上记录实际启动流程。验收时重新统一新旧样例的系统调度后端、主题和排序目标，比较请用文末[同条件复测](#性能复测)。

## P1 至 P5 运行、编辑与窗口

以下测试名均相对 `tests/`。回退位置指实施该批之前的提交，跨批依赖应从后往前处理。完整套件的数量包括当时已有的测试，每轮另有 27 个子测试。

| 阶段 | 关键行为与测试入口 | 验证结果 | 回退位置 |
| --- | --- | --- | --- |
| P1 | `test_run_controls.py`、`test_run_controls_binding.py` 和 `test_multi_instance_setting.py`。从准备、运行到收尾都禁止更改多开和启用多资源。最后一份释放后恢复。普通失败允许手动开始，原生清理失败只锁定该实例 | 731 项通过 | `933436b` |
| P2 | `test_editor_switch.py`、`test_task_targets.py`。先准备目标再提交。目标损坏、保存失败时保留原编辑上下文，回滚失败时禁止继续编辑。切回同 ID 后拒绝之前的勾选和拖放。隐藏和固定任务不随可见任务重排 | 747 项通过 | `517d791` |
| P3 | `test_form_edits.py`、`test_controller_fields.py`、`test_special_panels.py`、`test_option_isolation.py`。隔离同名分支与失败草稿，保留并发设备字段，过滤旧搜索和动画结果。手动启动前重试保存，无人值守读磁盘 | 首轮 790 项通过，1 项删除冲突测试的模拟协调器缺少选项服务。修正后专项 54 项和 2 个子测试通过，下一轮全量通过 | `a22f4bc` |
| P4 | `test_runtime_ui_replay.py`、`test_log_rendering.py`。切换时释放旧日志和预览订阅。连接过程中切走、同一配置换连接、点击旧帧或黑边均不会操作新设备 | 795 项通过 | `0b62542` |
| P5 | `test_window_components.py`、`test_log_archive.py`、`test_desktop_onboarding.py`、`test_window_prompts.py`、`test_main_window_shutdown.py`。覆盖导航、托盘、窗口位置、归档中取消、确认排队、引导重放、未保存提醒、关闭重入和直接退出 Qt | 824 项通过 | `fa819a7` |

## P6 更新与迁移

各行的回退位置是该批实施前的提交。回退代码前应让更新和迁移结束，另存待安装包和未恢复的备份。测试均为 Windows / Python 3.12 / Qt offscreen，文件测试使用临时目录。

| 阶段 | 专项验证 | 完整 pytest | 回退位置 |
| --- | --- | --- | --- |
| P6a | 更新器生命周期、资源锁、主窗口退出及桌面进程共 24 项。覆盖重复取消、结果与文件释放乱序、线程异常退出、切换后回调、退出等待 | 829 项及 27 个子测试通过 | `73829f4` |
| P6b | 42 项。验证在线、本地协议、热更新成功/失败/取消、替换和恢复失败、ZIP/7z/自解压包/tar.gz 及更新器工作目录。用本地文件按安装器的元数据协议读回，未实际替换正在使用的程序 | 853 项及 27 个子测试通过 | `0393767` |
| P6c | 12 项队列与生命周期测试，另跑桌面、边界、安装交接与资源回归。模拟检查后串行更新两包、重建真实列表、刷新失败、取消、旧事件重放、等待重启和退出清队 | 859 项及 27 个子测试通过 | `c004254` |
| P6d | 启动与安装器入口 21 项，另测从 B 启动并指定 A 的完整 Qt 进程、跨配置重载、同目录缓存分离、重启倒计时和旧通知。修正测试退出清理后，按原先触发 Qt 异常的顺序连续 3 次通过 58 项 | 880 项及 27 个子测试通过 | `17f8f16` |
| P6e | 25 项临时目录迁移用例和确认期间占用、IPC 拒绝等回归。覆盖文件与程序同目录、CLI 及预览占用、索引和设置保存失败、未完成回滚、6 个中断点后重新初始化 Desktop。不在真实用户目录搬移资源 | 906 项及 27 个子测试通过 | `5464fd4` |

## P7 其他页面

从 `aea7f12` 开始逐页迁移。设置与资源包完成后全量通过 939 项，迁移至 `322b81b` 后在新建环境中通过 971 项，两轮各另有 27 个子测试。

| 页面 | 实测场景 | 测试入口 |
| --- | --- | --- |
| 设置 | 初始化与重建零额外写入，运行中开关锁定，权限不足、快捷键冲突与保存失败、旧热键回调、通知测试完成及失败 | `test_settings_groups.py`、`test_multi_instance_setting.py` |
| 资源包 | 导入复制源目录，目标已存在时拒绝覆盖。路径失效只在资源标识唯一匹配时修复。删除前重新检查关联配置、占用及待处理操作。取消导入、许可证和欢迎内容跟随所选包 | `test_bundle_catalog.py`、`test_bundle_update.py` |
| 首页 | 资源切换更新标题、封面和最新可读版本说明。延迟导航期间切换配置不会把启动操作转交给新配置 | `test_dashboard_binding.py` |
| 计划任务 | 四类触发时间、跨时区显示、删除和启停失败、重载、页面关闭后等待登记结束。长配置名保留完整提示，操作列可见 | `test_schedule_binding.py`、`test_schedule_service_timezone.py` 及两套系统后端测试 |
| 开发工具与通用控件 | 仅 `--dev` 显示开发页。切换、启动、重启、日志回放、引导、路径选择晚到结果、公告和键盘打开链接 | `test_desktop_smoke.py`、`test_common_widgets.py`、`test_rich_text_labels.py` |

## P8 集成验收

### 旧入口和保留的调用方

- 任务页、快捷键、首页与开发工具共用 `RunControlsViewModel`。手动入口由 `RuntimeFacade.request_start` 和 `restart` 同步绑定目标，异步取得 `StartResult`。`start_button_status` 字典和信号、无消费者的 `tasks_loaded`、`frame_changed` 以及旧的整表保存入口已移除。
- `ConfigService.select` 取代旧属性写入和 `register_on_change`，等待保存成功再发布新索引。准备完成后目标被移除或资源路径被改动时，拒绝覆盖外部修改。复测了保存期间可见的 ID、拒绝后的原表单以及自动路径修复时发生的并发更正。
- `AppCommandDispatcher` 仍通过协调器的 `run_configuration` 和 `stop_configuration` 获取布尔结果。自动启动、IPC、系统调度和完成后操作沿用已保存值。修改这些调用方和协议前保留布尔接口。
- `ViewSignalBus` 继续分发配置、任务、选项、运行和计划变化。`active_runtime_changed` 同步使旧绑定失效。编辑事件缺少完整标识时重新读快照，不能直接写回。`RuntimeSignals` 绑定单一实例。换绑时断开旧连接，窗口销毁时 Qt 自动清理带接收对象的信号。页面销毁不取消已经交给 Desktop 的操作。
- 已移除各页面对全局 `update_stopped` 的监听。Desktop 以操作 ID、目标目录和批次处理结果。主程序待安装包与资源临时目录分开。迁移中断后从 `config/.resource-migration/manifest.json` 恢复，恢复失败保留材料并停止后续写入。

[全局信号](../app/common/signal_bus.py)保留 11 个仍有收发双方的通知。后续替换时，在同一批迁走表中双方后再删除对应声明。

| 通知 | 发送和接收 |
| --- | --- |
| `micaEnableChanged`、`background_image_changed`、`background_opacity_changed`、`home_cover_image_changed` | 外观设置更新窗口背景、合成效果或首页封面 |
| `title_changed`、`task_interface_layout_reset_requested` | 任务列表请求主窗口更新标题，设置页请求任务页重置三栏布局 |
| `info_bar_requested` | 页面和桌面服务请求主窗口显示一次性提示 |
| `request_log_zip`、`log_zip_started`、`log_zip_finished` | 日志组件请求归档，窗口归档组件反馈忙闲状态 |
| `desktop_exit_requested` | 完成后操作通过队列请求主窗口进入统一退出流程 |

`test_presentation_boundaries.py` 扫描 Core、CLI、Agent、Desktop、Presentation、View 和通用控件，覆盖相对导入、常量动态导入及绕过公开接口直接读取内部服务的情况。与已有的 `test_stage5_facade_boundaries.py`、`test_view_core_signal_guard.py` 一起运行。静态检查无法证明任意运行时拼接的名称都安全，动态绑定另由行为测试覆盖。

### 跨页面与进程

- 在 Qt 离屏进程中检查启动即运行、前后台切换、资源确认、预览、重复关闭、IPC 退出、直接退出 Qt、开发工具重启与引导。翻译测试对照英文源文案检查简中、繁中、日文的上下文和占位符，编译三份 QM。
- [截图与循环脚本](../tests/desktop_probe.py)在四种语言、100% 和 150% 下各输出 8 张图。首页、任务、设置、计划任务、资源包、监控和开发工具均有覆盖。任务页包含浅色和深色，实际窗口宽度为 1,280 和最小值 1,170 个逻辑像素。普通与长名称样例各 64 张，抽查截图并用断言检查侧栏标签宽度、长配置名提示和计划列表滚动范围。三栏拖动、重置、焦点和富文本键盘激活另见 `test_panel_splitter.py`、`test_form_edits.py`、`test_rich_text_labels.py`。
- [进程检查](../tests/desktop_entry_probe.py)先让旧版 `353baf3` 在临时安装目录切换并保存 A。新版 GUI 带 `--config-id=A --direct-run` 启动。CLI 对 A 返回 `CONFIG_BUSY`，B 正常完成。IPC 停止 A，`--reuse-existing` 切到 B，正常关闭后用 `--dev` 再开。每次核对配置 ID、名称、资源包、勾选、内置任务标识与时长。检查翻译日志、异常栈和崩溃记录。
- Windows 原生平台另用隐藏的测试窗口创建真实托盘图标，程序化调用显示、隐藏、双击激活和退出，最后销毁图标。临时进程实际注册、替换和注销快捷键，验证开始与停止组合冲突。未向用户桌面发送按键。
- 使用真实 `DeviceFinderWidget` 和 `DeviceSearch` 枚举 Win32 窗口，验证筛选无匹配和异步完成后恢复搜索按钮，没有自动选择设备。ADB 枚举完成，返回零台。未读取设备画面或发出设备操作。

复现升级时，`$old` 指向从 `353baf3` 单独导出的源码目录，先在其中运行 `python tools/lrelease.py`。再回到当前源码目录执行下列命令。最后一行需要没有用户配置的 Windows 发行目录，脚本复制到临时位置后运行。

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$env:PYTHONUTF8 = "1"
foreach ($language in "zh_CN", "zh_TW", "en_US", "ja_JP") {
    foreach ($scale in "1", "1.5") {
        python tests/desktop_probe.py "build/probe/$language-$scale" --language $language --scale $scale --images-only --matrix
        python tests/desktop_probe.py "build/probe/long-$language-$scale" --language $language --scale $scale --images-only --matrix --long-labels
    }
}
python tests/desktop_entry_probe.py --upgrade-from $old
python tests/desktop_entry_probe.py --upgrade-from $old --executable build/mfw-release/MFW.exe
```

### 全量与发行包

代码版本 `6845414`，Windows x64、Python 3.12.15、MaaFW 6.0.0。测试环境只影响本轮记录，版本约束以仓库依赖文件为准。

| 入口 | 结果 |
| --- | --- |
| 全新导出的源码，仅生成 QM，PySide6 6.12.1 | 1,040 项与 27 个子测试通过。两处第三方 QFluentWidgets 的 `QMouseEvent.pos()` 弃用警告 |
| 本机开发环境，含编译后的 Qt 资源，PySide6 6.12.0 | 同样通过 1,040 项与 27 个子测试 |
| 只有 `requirements-core.txt` 和 pytest 的独立环境 | CLI、原生执行、遥测共 47 项通过 |
| 开发说明、代码边界 | 将示例 JSON 与 fixture 对照，提取示例函数执行通过。93 个新增 Python 文件通过 Ruff。已有文件仍有历史提示 |
| Windows Nuitka 4.2 standalone | 由 Git 导出的源码生成 QM 和 RCC，包含真实更新器、Qt 平台插件、MaaFW 与 MaaAgentBinary。文件清单覆盖全部 850 个文件。源码和发行包均通过旧配置、双进程争用、IPC、再次启动和翻译检查 |
| 发行版 CLI 与内嵌 Agent | 两项工作流检查在本机用户目录通过。工作区直接启动的 Agent 有下述环境差异 |

发行包复验使用[打包流程](../.github/workflows/install.yml)中的两个测试。仅对当前终端设置可执行文件路径。结束后移除测试变量，再运行源码测试。

```powershell
$env:MFW_TEST_EXECUTABLE = (Resolve-Path build/mfw-release/MFW.exe).Path
try {
    python -m pytest -q tests/test_cli.py::test_noninteractive_wait_ignores_post_actions_and_reports_only_notification_intent tests/test_native_execution.py::test_agent_workers_run_original_scripts_in_isolation
} finally {
    Remove-Item Env:MFW_TEST_EXECUTABLE -ErrorAction SilentlyContinue
}
```

## 性能复测

使用 P0 版本和最终代码 `6845414`，在同一台 Windows 机器上各运行五个独立进程。两边均关闭背景合成、使用英文和空的模拟系统计划列表，只调换最后两个可移动普通任务。用原版入口时，需同步在 P0 测量脚本中做这些调整。表内是中位数和最小至最大耗时，单位为毫秒。仅代表本机的离屏样例，不含真实控制器连接或在线检查耗时。

| 操作 | 小配置旧版 | 小配置新版 | 大配置旧版 | 大配置新版 |
| --- | --- | --- | --- | --- |
| 首次可交互 | 2281.65 (2247.86–2394.23) | 982.65 (975.06–1016.30) | 3445.03 (3391.58–3463.03) | 2031.29 (1999.19–2041.00) |
| 切换配置 | 221.09 (216.22–225.01) | 212.52 (205.52–230.39) | 1563.82 (1534.95–1571.01) | 1455.31 (1442.65–1499.98) |
| 展开表单 | 9.61 (8.73–10.48) | 8.71 (8.37–13.67) | 97.90 (96.53–104.72) | 105.25 (95.55–106.11) |
| 调整顺序 | 5.20 (4.69–5.43) | 5.29 (4.76–5.63) | 64.60 (59.77–67.39) | 67.39 (65.08–76.73) |
| 追加 100 条日志 | 576.85 (571.68–587.57) | 155.18 (151.96–172.15) | 799.30 (787.25–877.82) | 328.24 (321.19–364.96) |

压力样例初次复测暴露了保存后重复读配置、表单重复处理和每条日志拷贝完整 Interface 的开销。改为使用写锁内合并结果、逐字段处理、绑定时获取图标和按需查询单个任务名。行控件只复用超出上限且已结束交互的项。

大配置有两项中位数略高。上一轮日志优化后，同条件下展开表单从 97.77 到 98.49 毫秒，排序从 61.22 到 64.62 毫秒。表中最后一轮分别多 7.35 和 2.79 毫秒。表单两轮波动范围有交叠，排序均有小幅开销。保留逐字段校验、完整 ID 顺序与隐藏位置校验，以及保存后独立快照。小配置两项差异均小于 1 毫秒。

50 次循环包含跨页、A 与 B 交替切换、重建表单、开启及关闭模拟预览。每轮结束只有当前日志存储有 1 个订阅，旧存储为 0。窗口内活动定时器 1 个，待处理协程 2 个（含测量协程），运行状态接收者 5 个，预览订阅 0 个。窗口销毁后两侧日志订阅均为 0。

每 10 轮的控件总数均为 1,130，等待动画和提示结束后为 1,120。进程常驻内存依次为 213.67、215.15、217.24、217.49 和 217.67 MiB。启动和首次打开旧任务各有一次补全写入，重复回填为零，单击勾选产生一次保存和一次 `task_modified`。这些结果覆盖本样例的对象和订阅计数，无法排除所有原生内存问题。

## 已知问题与未测范围

- 本机工作区内启动的原生 Agent 在 `AgentServer.start_up` 报 ZeroMQ `epoll.cpp:73` 和 `signaler.cpp:120`、Windows 错误 10038。使用相同工具链和参数分别编译 `353baf3` 和 `6845414`，两者都复现。把各自的发行目录原样复制到 `%LOCALAPPDATA%`，逐文件核对 SHA-256 后，两个版本均通过独立 CLI 和双 Agent 测试。尚未确定触发差异的环境因素。未改变原生通信方式或跳过测试。
- 迁移过程中，在 PySide6 6.12.0 的两次离屏子进程中观察到关闭完成后 Windows 访问冲突，分别涉及启动即运行和 IPC 退出。窗口现在在解释器退出前显式销毁，测试检查页面随之释放。后续重复运行及最终两套环境全量通过，仍未确认原生异常的根因。测试没有自动重试。
- 本机 Nuitka 报告 `maa` 包配置校验值不匹配和未跟随 `MaaAgentBinary` 的导入。打包日志确认包含 MaaAgentBinary 的 24 项数据，原生执行结果见上表。未在无开发工具和运行库的全新 Windows 主机上实测。
- 未实际点击系统托盘、发送全局快捷键、注册或触发系统计划、操作真实设备、测试系统提权或向外部渠道投递通知。更新交接在临时目录完成，没有覆盖现有安装。macOS、Linux 的标题栏、权限、控制器和系统调度只覆盖可离线验证的路径，仍需对应平台的交互验收。
