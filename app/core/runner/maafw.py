"""
MFW-ChainFlow Assistant
MFW-ChainFlow Assistant MaaFW核心
原作者: MaaXYZ
地址: https://github.com/MaaXYZ/MaaDebugger
修改:overflow65537
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from enum import Enum, IntEnum
from pathlib import Path
from typing import Any, Callable, Dict, List

import numpy
from maa.controller import Controller, NotificationType
from maa.resource import ResourceEventSink
from maa.tasker import TaskerEventSink
from maa.context import Context, ContextEventSink
from maa.controller import AdbController, Win32Controller
from maa.tasker import Tasker
from maa.resource import Resource
from maa.toolkit import Toolkit, AdbDevice, DesktopWindow
from maa.define import (
    LoggingLevelEnum,
    MaaAdbScreencapMethodEnum,
    MaaAdbInputMethodEnum,
    MaaMacOSInputMethodEnum,
    MaaMacOSScreencapMethodEnum,
    MaaWin32InputMethodEnum,
    MaaWin32ScreencapMethodEnum,
)

# 不同 maa 版本对 GamepadType 的导出名字不一致：
# - 新版本: MaaGamepadTypeEnum
# - 部分版本: MaaGamepadType（可能是 enum 或常量容器）
try:
    from maa.define import MaaGamepadTypeEnum  # type: ignore
except ImportError:  # pragma: no cover
    try:
        from maa.define import MaaGamepadType as MaaGamepadTypeEnum  # type: ignore
    except ImportError:  # pragma: no cover

        class MaaGamepadTypeEnum(IntEnum):
            Xbox360 = 0


from app.core.model import CoreError
from app.core.plan import DeviceSpec
from app.core.runner.agents import AgentGroup, agent_environment
from app.utils.screencap_lock import screencap_guard
from app.core.runner.recognition_roi import (
    extract_node_recognition_roi,
    extract_recognition_box,
)

logger = logging.getLogger(__name__)


CACHED_IMAGE_ERRORS = ("Failed to get cached image.", "Cached image failed")


class TaskRunResult(str, Enum):
    """单次任务运行的三态结果（MaaFw 6.0 起取消为独立终态）。"""

    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    def __bool__(self) -> bool:
        # 兼容既有按 bool 成功位判断的调用方
        return self is TaskRunResult.SUCCEEDED

    def __str__(self) -> str:
        return self.value


_init_lock = threading.Lock()
_initialized = False
_cache_limit_mb = 0
_save_draw = None


def configure_process(
    workdir: Path, cache_limit_mb: int = 0, save_draw: bool = False
) -> None:
    """Toolkit and the recognition cache are process-wide, not Tasker properties."""
    global _initialized, _cache_limit_mb, _save_draw
    with _init_lock:
        if not _initialized:
            Toolkit.init_option(str(workdir))
            Tasker.set_stdout_level(LoggingLevelEnum.Off)
            _initialized = True
        # These are live process settings shared by previews and every Tasker.
        if cache_limit_mb != _cache_limit_mb and apply_reco_image_cache_limit(
            cache_limit_mb
        ):
            _cache_limit_mb = cache_limit_mb
        if save_draw != _save_draw and Tasker.set_save_draw(save_draw):
            _save_draw = save_draw


def apply_reco_image_cache_limit(limit_mb: int | str) -> bool | None:
    """按配置设置 MaaFw 识别图缓存字节上限，0 用于取消先前的限制。"""
    try:
        limit_mb = int(limit_mb)
    except (TypeError, ValueError):
        return None
    if limit_mb < 0:
        return None
    setter = getattr(Tasker, "set_reco_image_cache_bytes", None)
    if not callable(setter):
        logger.warning("当前 MaaFw 版本不支持设置识别图缓存上限，已忽略")
        return None
    try:
        applied = bool(setter(limit_mb * 1024 * 1024))
    except Exception as exc:
        logger.warning("设置识别图缓存上限失败（%s MB）: %s", limit_mb, exc)
        return False
    if not applied:
        logger.warning("设置识别图缓存上限未生效（%s MB）", limit_mb)
    return applied


def parse_wechat_ocr_config(raw: Any) -> dict:
    """解析 WeChatOCR 配置 JSON；留空或非法时按 {}（自动发现）处理。"""
    if isinstance(raw, dict):
        return raw
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError) as exc:
        logger.warning("WeChatOCR 配置不是合法 JSON，按自动发现处理: %s", exc)
        return {}
    if not isinstance(parsed, dict):
        logger.warning("WeChatOCR 配置必须是 JSON 对象，按自动发现处理")
        return {}
    return parsed


def apply_wechat_ocr_config(resource: Any, config: dict | str | None) -> bool | None:
    """在 Resource.post_* 前按配置启用 WeChatOCR；未启用返回 None。"""
    if config is None:
        return None
    configure = getattr(resource, "configure_wechat_ocr", None)
    if not callable(configure):
        logger.warning(
            "当前 MaaFw 版本不支持 configure_wechat_ocr，已忽略 WeChatOCR 配置"
        )
        return None
    config = parse_wechat_ocr_config(config)
    try:
        applied = bool(configure(config))
    except Exception as exc:
        logger.warning("配置 WeChatOCR 失败: %s", exc)
        return False
    if not applied:
        logger.warning("配置 WeChatOCR 未生效，继续加载资源")
    return applied


try:
    from maa.controller import PlayCoverController
except ImportError:
    PlayCoverController = None

try:
    from maa.controller import GamepadController
except ImportError:
    GamepadController = None

try:
    from maa.controller import WlRootsController
except ImportError:
    WlRootsController = None

try:
    from maa.controller import MacOSController
except ImportError:
    MacOSController = None

try:
    from maa.controller import CustomController
except ImportError:
    CustomController = None

try:
    from maa.controller import LinuxController
except ImportError:
    LinuxController = None


class MaaContextSink(ContextEventSink):
    def __init__(self, emit_callback=None, *, roi_enabled=False):
        self.roi_enabled = roi_enabled
        self._emit_callback = emit_callback

    def _emit(self, payload: dict) -> None:
        if self._emit_callback is not None:
            self._emit_callback(payload)

    def on_raw_notification(self, context: Context, msg: str, details: dict):
        # 节点遥测与 focus 展示解耦：即使没有 focus/content，也把原始节点结果
        # 交给 Core 侧 TelemetryService 按 focus.trace 决定是否上报。
        # MaaFw 6.0：Context.Task.* 同样转发，供上层观测上下文任务生命周期。
        if msg.startswith("Node.") or msg.startswith("Context.Task."):
            self._emit({"name": "node", "message": msg, "details": details})

        if msg == "Node.Recognition.Succeeded" and details.get("Abort"):
            self._emit({"name": "abort", "task_id": details.get("task_id")})

        focus_entry = (details.get("focus") or {}).get(msg)
        if not focus_entry:
            return

        # 兼容两种格式：
        # 旧格式 (str): "focus": { "Node.Action.Starting": "{name} 开始执行" }
        # 新格式 (dict): "focus": { "Node.Action.Starting": { "content": "{name} 开始执行", "display": "toast" } }
        if isinstance(focus_entry, str):
            content = focus_entry
            display = ["log"]
            trace = msg == "Node.PipelineNode.Failed"
        elif isinstance(focus_entry, dict):
            content = focus_entry.get("content", "")
            raw_display = focus_entry.get("display", "log")
            raw_trace = focus_entry.get("trace")
            trace = (
                raw_trace
                if isinstance(raw_trace, bool)
                else msg == "Node.PipelineNode.Failed"
            )
            if isinstance(raw_display, list):
                display = raw_display
            else:
                display = [raw_display]
        else:
            return

        if not content:
            return

        # 替换占位符
        content = content.replace("{name}", details.get("name", ""))
        content = content.replace("{task_id}", str(details.get("task_id", "")))
        content = content.replace("{list}", str(details.get("list", "")))

        self._emit(
            {
                "name": "context",
                "details": content,
                "display": display,
                "trace": trace,
                "message": msg,
                "context_meta": {
                    "name": details.get("name", ""),
                    "task_id": str(details.get("task_id", "")),
                    "list": details.get("list", ""),
                },
            }
        )

    def on_node_next_list(
        self,
        context: Context,
        noti_type: NotificationType,
        detail: ContextEventSink.NodeNextListDetail,
    ):
        pass

    def on_node_action(
        self,
        context: Context,
        noti_type: NotificationType,
        detail: ContextEventSink.NodeActionDetail,
    ):
        pass

    def on_node_recognition(
        self,
        context: Context,
        noti_type: NotificationType,
        detail: ContextEventSink.NodeRecognitionDetail,
    ):
        if not self.roi_enabled:
            return

        if noti_type == NotificationType.Starting:
            box = extract_node_recognition_roi(context, detail.name)
            if not box:
                return
            self._emit(
                {
                    "name": "recognition_roi",
                    "phase": "recognizing",
                    "node": detail.name,
                    "box": list(box),
                }
            )
            return

        if noti_type in (NotificationType.Failed, NotificationType.Cancelled):
            self._emit(
                {
                    "name": "recognition_roi",
                    "clear": True,
                    "node": detail.name,
                }
            )
            return

        if noti_type != NotificationType.Succeeded:
            return

        reco_detail = None
        try:
            reco_detail = context.tasker.get_recognition_detail(detail.reco_id)
        except Exception as exc:
            logger.debug("获取识别详情失败 reco_id=%s: %s", detail.reco_id, exc)

        box = extract_recognition_box(reco_detail)
        if not box:
            return

        algorithm = getattr(reco_detail, "algorithm", "") if reco_detail else ""
        self._emit(
            {
                "name": "recognition_roi",
                "phase": "hit",
                "node": detail.name,
                "reco_id": detail.reco_id,
                "box": list(box),
                "algorithm": algorithm,
            }
        )


class MaaResourceEventSink(ResourceEventSink):
    def __init__(self, emit_callback=None):
        self._emit_callback = emit_callback

    def on_raw_notification(self, resource: Resource, msg: str, details: dict):
        pass

    def on_resource_loading(
        self,
        resource: Resource,
        noti_type: NotificationType,
        detail: ResourceEventSink.ResourceLoadingDetail,
    ):
        if self._emit_callback is not None:
            # 保持 name/status 键不变；补充加载诊断字段
            self._emit_callback(
                {
                    "name": "resource",
                    "status": noti_type.value,
                    "res_id": detail.res_id,
                    "path": detail.path,
                    "errors": detail.errors,
                }
            )


class MaaTaskerEventSink(TaskerEventSink):
    def __init__(self, emit_callback=None):
        self._emit_callback = emit_callback

    def on_raw_notification(self, tasker: Tasker, msg: str, details: dict):
        pass

    def on_tasker_task(
        self,
        tasker: Tasker,
        noti_type: NotificationType,
        detail: TaskerEventSink.TaskerTaskDetail,
    ):
        if self._emit_callback is not None:
            payload = {
                "name": "task",
                "task": detail.entry,
                "status": noti_type.value,
            }
            task_id = getattr(detail, "task_id", None)
            if task_id is not None:
                payload["task_id"] = task_id
            self._emit_callback(payload)


class MaaFW:
    """Blocking native API. Submitting/stopping is independent from waiting."""

    def __init__(
        self,
        callback: Callable[[dict], None] | None = None,
        *,
        roi_enabled: bool = False,
        wechat_ocr: dict | str | None = None,
    ):
        self.callback = callback
        self.roi_enabled = roi_enabled
        self.wechat_ocr = wechat_ocr
        self.controller: Controller | None = None
        self.resource: Resource | None = None
        self.tasker: Tasker | None = None
        self.agents = AgentGroup(self._emit)
        self._lifecycle_lock = threading.RLock()
        self._submission = threading.Lock()
        self._cancel = threading.Event()
        self._job = None
        self._stop_job = None
        self._returned = threading.Event()
        self._returned.set()
        self._load_sink = None
        # Maa's C callbacks hold borrowed pointers. Unregistering a sink does
        # not revoke pointers already copied by the native dispatcher.
        self._task_sinks = None
        self._resource_sink = None
        self._call = None
        self.aborted = False
        self.cached_image_failed = False

    configure_process = staticmethod(configure_process)

    def begin_run(self, cancelled: threading.Event) -> None:
        with self._submission:
            if self._job is not None or self.tasker is not None:
                raise RuntimeError("Previous task has not been released")
            self._cancel = cancelled
            self._stop_job = None

    def _emit(self, payload: dict) -> None:
        if self.callback is not None:
            try:
                self.callback(payload)
            except Exception:
                logger.exception("Native callback failed")

    @staticmethod
    def detect_adb() -> List[AdbDevice]:
        return Toolkit.find_adb_devices()

    @staticmethod
    def detect_win32hwnd(window_regex: str) -> List[DesktopWindow]:
        windows = Toolkit.find_desktop_windows()
        return [win for win in windows if re.search(window_regex, win.window_name)]

    def connect_adb(
        self,
        adb_path: str,
        address: str,
        screencap_method: int = 0,
        input_method: int = 0,
        config: Dict | None = None,
    ) -> bool:
        screencap_method = MaaAdbScreencapMethodEnum(screencap_method)
        input_method = MaaAdbInputMethodEnum(input_method)
        controller = AdbController(
            adb_path, address, screencap_method, input_method, config or {}
        )
        return self._connect_controller(
            controller,
            f"连接 ADB 设备失败: {adb_path} {address}",
        )

    def connect_win32hwnd(
        self,
        hwnd: int | None,
        screencap_method: int = MaaWin32ScreencapMethodEnum.DXGI_DesktopDup,
        mouse_method: int = MaaWin32InputMethodEnum.Seize,
        keyboard_method: int = MaaWin32InputMethodEnum.Seize,
    ) -> bool:
        # hwnd 可为 None：以空句柄连接本机，之后由 pipeline 的 BindTarget 绑定窗口
        screencap_method = (
            screencap_method or MaaWin32ScreencapMethodEnum.DXGI_DesktopDup
        )
        mouse_method = mouse_method or MaaWin32InputMethodEnum.Seize
        keyboard_method = keyboard_method or MaaWin32InputMethodEnum.Seize
        controller = Win32Controller(
            hwnd,
            screencap_method=screencap_method,
            mouse_method=mouse_method,
            keyboard_method=keyboard_method,
        )
        return self._connect_controller(
            controller,
            f"连接 Win32 窗口失败: {hwnd}",
        )

    def connect_playcover(self, address: str, uuid: str) -> bool:
        if PlayCoverController is None:
            raise RuntimeError("当前安装的 maa 版本不支持 PlayCoverController")
        controller = PlayCoverController(address, uuid)
        return self._connect_controller(
            controller,
            f"连接 PlayCover 失败: {address} {uuid}",
        )

    def connect_custom_controller(
        self, library_path: str, config: Dict | None = None
    ) -> bool:
        """从项目提供的原生动态库创建并连接 Custom 控制器。"""
        if CustomController is None:
            raise RuntimeError("当前安装的 maa 版本不支持 CustomController")
        controller = CustomController.from_library(library_path, config or {})
        return self._connect_controller(
            controller,
            f"连接 Custom 控制器失败: {library_path}",
        )

    def connect_gamepad(
        self,
        hwnd: int,
        gamepad_type: int = MaaGamepadTypeEnum.Xbox360,
        screencap_method: int = MaaWin32ScreencapMethodEnum.DXGI_DesktopDup,
    ) -> bool:
        if GamepadController is None:
            raise RuntimeError("当前安装的 maa 版本不支持 GamepadController")
        controller = GamepadController(hwnd, gamepad_type, screencap_method)
        return self._connect_controller(
            controller,
            f"连接手柄控制器失败: {hwnd} {gamepad_type}",
        )

    def connect_wlroots(
        self,
        wlr_socket_path: str,
        use_win32_vk_code: bool = False,
    ) -> bool:
        if WlRootsController is None:
            raise RuntimeError("当前安装的 maa 版本不支持 WlRootsController")
        controller = WlRootsController(wlr_socket_path, use_win32_vk_code)
        return self._connect_controller(
            controller,
            f"连接 wlroots socket 失败: {wlr_socket_path}",
        )

    def connect_linux(self, config: Dict) -> bool:
        """按 config 字典创建并连接 Linux 控制器（Wlr/ExtImage/Weston 等）。"""
        if LinuxController is None:
            raise RuntimeError("当前安装的 maa 版本不支持 LinuxController")
        controller = LinuxController(config)
        return self._connect_controller(
            controller,
            f"连接 Linux 控制器失败: {config}",
        )

    def connect_macos(
        self,
        window_id: int,
        screencap_method: int = MaaMacOSScreencapMethodEnum.ScreenCaptureKit,
        input_method: int = MaaMacOSInputMethodEnum.GlobalEvent,
    ) -> bool:
        if MacOSController is None:
            raise RuntimeError("当前安装的 maa 版本不支持 MacOSController")
        screencap_method = (
            screencap_method or MaaMacOSScreencapMethodEnum.ScreenCaptureKit
        )
        input_method = input_method or MaaMacOSInputMethodEnum.GlobalEvent
        controller = MacOSController(window_id, screencap_method, input_method)
        return self._connect_controller(
            controller,
            f"连接 macOS 窗口失败: {window_id}",
        )

    @staticmethod
    def _deactivate_controller(controller: Controller) -> None:
        controller.post_inactive().wait()

    def _connect_controller(self, controller: Controller, failure_message: str) -> bool:
        # 连接完成前仅使用局部变量；失败/半初始化对象不能暴露给其它运行时逻辑。
        with self._lifecycle_lock:
            try:
                connected = controller.post_connection().wait().succeeded
            except Exception:
                try:
                    self._deactivate_controller(controller)
                except Exception as exc:
                    logger.debug("回收连接异常的控制器失败: %s", exc)
                raise

            if not connected:
                logger.error(failure_message)
                try:
                    self._deactivate_controller(controller)
                except Exception as exc:
                    logger.debug("回收连接失败的控制器失败: %s", exc)
                return False

            previous_controller = self.controller
            if (
                previous_controller is not None
                and previous_controller is not controller
            ):
                try:
                    self._deactivate_controller(previous_controller)
                except Exception as exc:
                    logger.error("停用旧控制器失败，放弃发布新控制器: %s", exc)
                    try:
                        self._deactivate_controller(controller)
                    except Exception as cleanup_exc:
                        logger.debug("回收新控制器失败: %s", cleanup_exc)
                    return False
            self.controller = controller
            return True

    def deactivate_controller(self) -> None:
        """串行停用并移除当前控制器，供重连流程安全调用。"""
        with self._lifecycle_lock:
            controller = self.controller
            if controller is None:
                return
            try:
                self._deactivate_controller(controller)
            finally:
                if self.controller is controller:
                    self.controller = None

    def load_resource(self, directory: str | Path, gpu_index: int = -1) -> bool:
        with self._lifecycle_lock:
            if self.resource is None:
                self.resource = Resource()
                sink = MaaResourceEventSink(self._emit)
                self._resource_sink = sink
                self._load_sink = self.resource.add_sink(sink)
                if gpu_index == -2:
                    self.resource.use_cpu()
                elif isinstance(gpu_index, int) and gpu_index >= 0:
                    self.resource.use_directml(gpu_index)
                else:
                    self.resource.use_auto_ep()
                apply_wechat_ocr_config(self.resource, self.wechat_ocr)
            return self.resource.post_bundle(directory).wait().succeeded

    def resource_hash(self) -> str:
        value = getattr(self.resource, "hash", "")
        if callable(value):
            value = value()
        return str(value or "").strip()

    def prepare_tasker(self) -> Tasker:
        with self._lifecycle_lock:
            if self.tasker is not None:
                return self.tasker
            if self.resource is None or self.controller is None:
                raise CoreError("NATIVE_NOT_READY")
            tasker = Tasker()
            if not tasker.bind(self.resource, self.controller) or not tasker.inited:
                raise CoreError("TASKER_NOT_INITIALIZED")
            self.tasker = tasker
            return tasker

    def start_agents(
        self, entries: tuple[dict, ...], device: DeviceSpec, version: str, language: str
    ) -> None:
        with self._lifecycle_lock:
            self.prepare_tasker()
            if entries and not self._cancel.is_set():
                self.agents.start(
                    entries,
                    device,
                    agent_environment(device, version, language),
                    self.resource,
                    self.controller,
                    self.tasker,
                    self._cancel,
                )

    def _detach_task_sinks(self) -> None:
        if self._task_sinks is None:
            return
        assert self.tasker is not None
        context_id, sink_id, *_ = self._task_sinks
        try:
            if context_id is not None:
                self.tasker.remove_context_sink(context_id)
        finally:
            if sink_id is not None:
                self.tasker.remove_sink(sink_id)
        self._task_sinks = None

    def run_task(
        self, entry: str, pipeline_override: dict | None = None
    ) -> TaskRunResult:
        """One native submission. Hold no lifecycle or submission lock in wait()."""
        with self._lifecycle_lock:
            if self._cancel.is_set():
                return TaskRunResult.CANCELLED
            if not self._returned.is_set():
                raise CoreError("TASK_BUSY")
            tasker = self.prepare_tasker()
            self.agents.check()
            # Per-call sinks also prevent a queued callback from a different job
            # being attributed to this task. Keep them alive through wait().
            token = object()

            def on_task(payload: dict) -> None:
                if self._call is not token:
                    return
                if payload["name"] == "abort":
                    self.aborted = True
                details = payload.get("details")
                if (
                    isinstance(details, dict)
                    and details.get("error") in CACHED_IMAGE_ERRORS
                ):
                    self.cached_image_failed = True
                self._emit(payload)

            context_sink = MaaContextSink(on_task, roi_enabled=self.roi_enabled)
            task_sink = MaaTaskerEventSink(on_task)
            self._detach_task_sinks()
            context_id = tasker.add_context_sink(context_sink)
            try:
                sink_id = tasker.add_sink(task_sink)
            except Exception:
                if context_id is not None:
                    tasker.remove_context_sink(context_id)
                raise
            self._task_sinks = (context_id, sink_id, context_sink, task_sink)
            self.aborted = self.cached_image_failed = False
            self._returned.clear()
        try:
            with self._submission:
                if self._cancel.is_set():
                    return TaskRunResult.CANCELLED
                self._call = token
                self._job = job = tasker.post_task(entry, pipeline_override or {})
            job.wait()
            status = job.status
            if status.cancelled:
                return TaskRunResult.CANCELLED
            self.agents.check()
            if status.succeeded:
                return TaskRunResult.SUCCEEDED
            return TaskRunResult.FAILED
        finally:
            self._call = None
            with self._submission:
                self._job = None
            # post_stop is a separate native task. Its notifications may
            # already be traversing these same sinks as job.wait() returns.
            # Unregister only between submissions or after wait_stopped().
            self._returned.set()

    def request_stop(self) -> None:
        """Signal cancellation or post_stop once. Never wait for native completion here."""
        self._cancel.set()
        with self._submission:
            if self._job is not None and self._stop_job is None and not self._job.done:
                assert self.tasker is not None
                self._stop_job = self.tasker.post_stop()

    def wait_stopped(self) -> None:
        """A stop Job finishing does not imply native task callbacks have returned."""
        with self._submission:
            stop = self._stop_job
        try:
            if stop is not None:
                stop.wait()
        finally:
            # Even a failed stop RPC does not release the original native job.
            self._returned.wait()
            tasker = self.tasker
            while tasker is not None and tasker.running:
                time.sleep(0.03)
            with self._submission:
                if self._stop_job is stop:
                    self._stop_job = None

    def release(self, *, keep_controller: bool = False) -> None:
        """Release only after every in-flight operation has returned."""
        errors = []

        def attempt(action, *args):
            try:
                return action(*args)
            except Exception as exc:
                errors.append(exc)

        with self._lifecycle_lock:
            try:
                self.wait_stopped()
            except Exception as exc:
                # A stop RPC can fail even though the original task finished.
                if not self._returned.is_set() or (self.tasker and self.tasker.running):
                    raise
                errors.append(exc)
            attempt(self._detach_task_sinks)
            attempt(self.agents.close)
            self.tasker = None
            self._task_sinks = None
            if self.resource is not None:
                if self._load_sink is not None:
                    attempt(self.resource.remove_sink, self._load_sink)
                    self._load_sink = None
                if attempt(self.resource.clear) is False:
                    errors.append(CoreError("RESOURCE_CLEAR_FAILED"))
                self.resource = None
            self._resource_sink = None
            self._stop_job = None
            if not keep_controller:
                attempt(self.deactivate_controller)
        if errors:
            raise ExceptionGroup("Native cleanup failed", errors)

    def has_cached_image_error(self) -> bool:
        if self.cached_image_failed:
            return True
        if self.controller is None:
            return False
        try:
            with screencap_guard():
                _ = self.controller.cached_image
        except RuntimeError as exc:
            return str(exc) in CACHED_IMAGE_ERRORS
        except Exception:
            pass
        return False

    def set_display(
        self, short: int | None, long: int | None, raw: bool | None
    ) -> None:
        if not (short or long or raw):
            return
        if self.controller is None:
            raise CoreError("DEVICE_NOT_CONNECTED")
        if short:
            self.controller.set_screenshot_target_short_side(short)
        if long:
            self.controller.set_screenshot_target_long_side(long)
        if not (short or long) and raw:
            self.controller.set_screenshot_use_raw_size(True)

    def click(self, x: int, y: int) -> bool:
        if self.controller is None:
            raise CoreError("DEVICE_NOT_CONNECTED")
        return self.controller.post_click(x, y).wait().succeeded

    def screencap_test(self) -> numpy.ndarray | None:
        if not self.controller:
            raise RuntimeError("Controller not initialized")

        # 与 Monitor / 其它 Python 侧截图串行，避免 MuMu extras 等原生缓冲并发踩踏
        with screencap_guard():
            # MaaFw's get() reads cached_image even after a failed capture.
            # Verify this job before handing out a previous window's pixels.
            job = self.controller.post_screencap().wait()
            if not job.succeeded:
                return None
            frame = job.get()
            if frame is None:
                return frame
            return numpy.ascontiguousarray(frame.copy())
