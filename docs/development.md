# 开发说明

## 启动

在项目根目录使用 Python 3.12。桌面开发和测试依赖见 [requirements-dev.txt](../requirements-dev.txt)。

```powershell
python -m pip install -r requirements-dev.txt
python tools/lrelease.py
python main.py --help
```

MFW 参数写在分隔符 `--` 之前，后面的参数仅传给 Qt。

| 参数 | 行为 |
| --- | --- |
| `--config-id <ID>` 或 `--config-id=<ID>` | 启动后切换到指定配置 |
| `--direct-run` | 启动后直接运行任务流 |
| `--dev` | 本次启动显示开发工具。旧配置里的调试开关不再单独启用该页 |
| `--reuse-existing` | 将请求交给同一安装目录的已有实例 |
| `--force-restart` | 强制重启同目录下已有实例，可能中断正在运行的任务 |

```powershell
python main.py --config-id default --direct-run --dev
python main.py --config-id=default --direct-run -- -platform windows:darkmode=1
MFW.exe --direct-run --force-restart --config-id c_08b08298fcf340d8a028ee63503125e2
```

## 桌面 UI 开发

改动界面时先核对[视觉与动效规范](ui_visual_motion_plan.md)。[布局与性能验收](ui_visual_motion_validation.md#复现步骤)提供七页截图对照、加载耗时、静态模式和 Windows 绘制检查的复现命令。

[main.py](../main.py) 先区分 CLI、内嵌 Agent 与桌面进程。桌面入口在创建启动对话框前安装翻译，然后通过 [assembly.py](../app/view/main_window/assembly.py) 装配主窗口、启动请求和 IPC 分发器。退出时等待异步清理，最后在 Qt 仍可用时销毁窗口树。

| 改动 | 从这里开始 | 约束 |
| --- | --- | --- |
| 页面、焦点和动画 | [pages.py](../app/view/main_window/pages.py)、[navigation.py](../app/view/main_window/navigation.py)、[通用控件](../app/widget/) | 页面只持有展示相关的对象。静态内容和普通外观设置可以直接绑定 |
| 运行按钮、任务行、配置列表 | [presentation/task](../app/presentation/task/)、[RuntimeFacade](../app/desktop/facade/runtime_facade.py) | 用运行阶段、占用和提交中的命令推导权限。执行锁由 Core 获取，界面禁用不能替代提交校验 |
| 单项保存和切换配置 | [contracts.py](../app/desktop/contracts.py)、[Facade](../app/desktop/facade/)、[coordinator.py](../app/desktop/coordinator.py) | `EditorTarget` 包含配置 ID 和修订号。切回同一配置也要重新校验。准备编辑上下文后，在写锁内比较原索引。外部已改动时保留旧选择 |
| 表单、资源和控制器 | [presentation/options](../app/presentation/options/)、[option_framework](../app/view/task_interface/components/option_framework/)、[FormEdits](../app/desktop/form_edits.py) | 控件只提交变动字段。Desktop 校验当前绑定、合并和保存，成功后发布快照 |
| 监控和日志 | [监控](../app/view/monitor/)、[日志绑定](../app/presentation/task/logs.py)、[归档](../app/desktop/log_archive.py) | 切换时断开旧绑定，在新订阅上回放。预览只接收当前连接的帧和点击。归档工作线程接收独立数据 |
| 资源包、更新和启动 | [bundles.py](../app/desktop/bundles.py)、[updates.py](../app/desktop/updates.py)、[startup.py](../app/desktop/startup.py)、[resource_migration.py](../app/desktop/resource_migration.py) | 页面按操作 ID 读取进度。Desktop 管理队列、资源重载、迁移恢复和启动去重，单次更新由独立引擎处理 |
| 计划任务和退出 | [schedule.py](../app/presentation/schedule.py)、[schedule_service.py](../app/desktop/schedule_service.py)、[lifetime.py](../app/desktop/lifetime.py) | 计划表单收集本地时间，系统后端管理注册。应用退出时统一等待后台操作，页面重建不停止任务 |

需要组合状态、协调异步工作或过滤迟到回调时才引入 ViewModel。`app/presentation` 使用数据契约、桌面公开接口、Core 的无副作用数据工具和必要的 QtCore 类型。新增模块应同时通过[依赖检查](../tests/test_presentation_boundaries.py)与[视图信号检查](../tests/test_view_core_signal_guard.py)。

### 示例 · 在两个分支下增加多行备注

[测试样例](../tests/test_form_edits.py)中的配置 A 有任务 T。`choice` 的 `a`、`b` 两个分支都引用 `pair`。给 `pair.inputs` 增加 `memo`，即可复用多行控件和逐字段保存。Interface 片段如下。

```json
{
  "task": [{"name": "Daily", "entry": "Start", "option": ["choice"]}],
  "option": {
    "choice": {
      "type": "select",
      "default_case": "a",
      "cases": [{"name": "a", "option": "pair"}, {"name": "b", "option": "pair"}]
    },
    "pair": {
      "type": "input",
      "label": "Credentials",
      "inputs": [
        {"name": "account", "verify": "^\\d+$", "default": "0"},
        {"name": "memo", "multiline": true},
        {"name": "password", "password": true}
      ]
    }
  }
}
```

1. [FormViewModel.snapshot()](../app/presentation/options/form.py) 同时取得 `binding`、字段结构和显示值。`FormTarget` 在编辑目标之外还包含任务 ID、选择序号、控制器与资源。异步回调必须沿用创建时的绑定。
2. [OptionWidget](../app/view/task_interface/components/option_widget.py) 核对动画完成时的目标，再调用 [OptionFormWidget](../app/view/task_interface/components/option_framework/option_form_widget.py) 的 `build_from_structure`。先回填，再用 `bind_fields` 连接变化。控件类型由[注册表](../app/view/task_interface/components/option_framework/items/registry.py)选择，输入框由 [line_edit_factory.py](../app/view/task_interface/components/option_framework/items/line_edit_factory.py) 创建。回填时用 `QSignalBlocker` 保留原来的屏蔽状态。
3. 编辑 `a` 下的备注时，`bind_fields` 只提交 `FormField(("choice", "a", "pair"), "memo", kind="inputs")` 和新文本。已有文本框保留焦点。切换父项时只变更对应子控件的可见性，读写都用分支名称区分同名字段。
4. `FormViewModel.edit` 交给 `options.edit`。[option_fields.py](../app/desktop/option_fields.py) 校验路径、类型和输入，再在副本上修改对应分支。写入时通过 `save_config(..., return_snapshot=True)` 直接取得写锁内合并的独立快照，成功后服务才发布结果。文本失败时，`form_values(binding)` 提供原目标的草稿，`get_options()` 仍返回已保存值。密码字段带 `secret=True`，避免将原值写入日志、摘要或调试输出。
5. 手动开始、单项执行、从此处开始、快捷键和开发工具重启都会先尝试保存目标配置的草稿。仍失败时阻止启动，重启也不会先停原任务。自动启动、IPC、定时任务和完成后操作只读取已保存配置。

以下用例可放在 [test_form_edits.py](../tests/test_form_edits.py) 中，复用该文件的 `form`、`field` 和 `entry`。模拟备注保存失败，再保存同组的账号，检查磁盘、快照和草稿各自的结果。

```python
def test_memo_failure_stays_in_its_branch(form):
    from unittest.mock import patch

    services, repo, binding = form
    api = services.options
    with patch.object(services._config_repo, "save_config", return_value=False):
        assert not api.edit(binding, field("memo"), "draft")
    assert api.edit(binding, field("account"), "23")
    saved = next(t for t in repo.get("A").tasks if t.item_id == "T").task_option
    assert entry(saved) == {"account": "23", "memo": "old"}
    assert entry(saved, "b")["memo"] == "keep"
    assert entry(api.get_options())["memo"] == "old"
    assert entry(api.form_values(binding))["memo"] == "draft"
    assert api.flush(binding.editor)
    assert entry(api.get_options())["memo"] == "draft"
```

### 验证

```powershell
$env:PYTHONUTF8 = "1"
$env:QT_QPA_PLATFORM = "offscreen"
python -m pytest -q tests/test_form_edits.py tests/test_task_option_sync.py tests/test_option_isolation.py
python -m pytest -q tests/test_presentation_boundaries.py tests/test_view_core_signal_guard.py
python -m pytest tests -q
python tests/desktop_entry_probe.py
```

修改文案要保留 `tr` 上下文或同步更新三份 [TS 文件](../app/i18n/)。运行 `python tools/lrelease.py`，如已编译过资源或要打包，再运行 `python tools/rcc_resources.py`。`python -m pytest -q tests/test_ui_translations.py` 会检查翻译、占位符和启动对话框。截图、循环、无 Qt 的 CLI 与发行包检查见[验收记录](ui_rewrite_validation.md)。

## 更新模块

[重构计划与验收矩阵](update_refactor_plan.md)列出了两种来源的检查、下载和安装规则。改动时先确认属于哪一层。

- [请求快照](../app/desktop/update_request.py)在入队时读取配置。`force_github` 开启或目标无 RID 时跳过 Mirror，不读取 CDK。只有 GitHub 使用应用内配置的 HTTP 或 SOCKS5 代理。
- [策略](../app/update/policy.py)和[引擎](../app/update/engine.py)不依赖 Qt。`check()` 查版本和 CDK 状态，不传递直链。`update()` 按本次凭据独立请求，Mirror 确认目标后只回退到同一 GitHub tag。
- [下载](../app/update/downloader.py)和[归档预检](../app/update/archives.py)只处理本次暂存副本。原地安装由[热更新事务](../app/update/hotfix.py)负责，需要重启时由[安装交接](../app/utils/local_update.py)发布包和元数据。
- [工作线程](../app/desktop/update_worker.py)只传递进度、结果和取消请求。[展示状态](../app/desktop/update_state.py)用凭据修订号和 RID 隔离 CDK 提示。页面不得用检查缓存跳过或启动下载。

离线测试从 [HTTP 替身](../tests/update_http.py)注入响应，保留两套来源适配器和真实文件操作。[端到端用例](../tests/test_update_end_to_end.py)还覆盖工作线程、队列和编辑器重载。不要在测试或日志中放入真实 CDK、Token 和签名下载地址。

## 打包

Windows、Linux 与 macOS 均由 `.github/workflows/install.yml` 中的 Nuitka job 构建主程序。更新器在独立仓库 [overflow65537/MFW-Updater](https://github.com/overflow65537/MFW-Updater) 使用 Go 编译为单文件。主仓库 CI 通过 `tools/packaging/fetch_mfw_updater.py` 下载最新 Release，将更新器直接放入发行根。Linux 主程序使用 `onefile`；macOS 主程序使用 `app-dist`。macOS 还需 `imageio`（见 `requirements-nuitka.txt`）以将 PNG 图标转为 `.icns`：

```bash
python -m pip install -r requirements-nuitka.txt
python -m nuitka --mode=onefile --enable-plugin=pyside6 \
  --linux-icon=app/assets/icons/logo.png --output-filename=MFW main.py
python -m nuitka --mode=app-dist --enable-plugin=pyside6 \
  --macos-app-mode=gui --macos-app-icon=app/assets/icons/logo.png main.py
```

更新器源码与打包见独立仓库 [overflow65537/MFW-Updater](https://github.com/overflow65537/MFW-Updater)（本地路径 `D:\WorkSpace\MFW-Updater`）。

Windows 的 `MFWUpdater.exe` 与 `MFW.exe` 同级。Linux 和 macOS 的 `MFWUpdater` 与 `MFW` 或 `MFW.app`、`maafw/` 同级。`interface.json(c)`、`resource/`、`bundle/` 和 `config/` 必须保留在主程序外部；调试更新流程时也应从该发行根启动程序。

确认重启后，桌面端将发行根的更新器移到运行路径，留出原路径用于更新器自身升级。Windows 使用 `MFWUpdater1.exe`，Linux 和 macOS 使用 `update/MFWUpdater1`。更新器会保护这两个路径。增量包未包含更新器时，下一次更新沿用运行副本。

