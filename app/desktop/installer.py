"""Run the external updater from the installation root, preserving launch arguments."""

import os
import subprocess
import sys
from pathlib import Path

from app.utils.install_paths import (
    prepare_updater_runtime_copy,
    resolve_install_anchor,
    resolve_install_root,
    resolve_updater_paths,
)
from app.utils.logger import logger
from mfw_cli import FLAG_DIRECT_RUN


def _is_running_with_admin_privileges() -> bool:
    """检查当前进程是否具有管理员/root 权限。"""
    if sys.platform.startswith("win32"):
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (
            AttributeError,
            OSError,
        ) as exc:  # pragma: no cover - admin 检测失败日志仍然有价值
            logger.error("检查管理员权限失败: %s", exc)
            return False

    return False


def _start_windows_process_with_admin(
    executable: Path,
    args: list[str],
    *,
    working_dir: Path | str,
) -> None:
    """使用 ShellExecuteW(runas) 在 Windows 上以管理员权限启动更新器。

    ``working_dir`` 必须是安装根：更新器按 cwd 定位 ``update/new_version``，
    不可用更新器可执行文件所在目录（``MFWUpdater1/``）。
    """
    import ctypes

    cmdline = subprocess.list2cmdline(args)
    working_dir_str = str(working_dir)
    result = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", str(executable), cmdline, working_dir_str, 1
    )
    if result <= 32:
        # ShellExecuteW: 2=SE_ERR_FNF, 5=SE_ERR_ACCESSDENIED
        if result == 2:
            raise FileNotFoundError(str(executable))
        if result == 5:
            raise PermissionError(str(executable))
        raise RuntimeError(f"以管理员权限启动更新器失败: ShellExecuteW 返回值 {result}")


def launch_updater_process(*extra_args: str) -> None:
    """启动更新器进程的底层实现，由调用方负责异常处理/提示。"""
    extra_arg_list = list(extra_args)
    install_root = resolve_install_root()
    install_anchor = resolve_install_anchor()
    parent_pid = os.getpid()
    parent_args = ["--parent-pid", str(parent_pid)]
    try:
        import psutil
    except ImportError:
        logger.debug("psutil unavailable, sending parent PID only")
    else:
        try:
            parent_args.extend(
                ["--parent-create-time", str(psutil.Process(parent_pid).create_time())]
            )
        except (psutil.Error, OSError) as exc:
            logger.debug("获取进程创建时间失败: %s", exc)
    parent_args.extend(["--mfw-exe-path", str(install_anchor)])
    current_entry = (
        install_anchor if install_anchor.exists() else Path(sys.argv[0]).resolve()
    )
    if current_entry.name:
        parent_args.extend(["--startup-executable-name", current_entry.name])

    _, resolved_executable = resolve_updater_paths(install_root)
    if not resolved_executable.is_file():
        raise FileNotFoundError(str(resolved_executable))
    args = ["-update", *parent_args, "--shutdown-timeout", "180", *extra_arg_list]
    cmd = [str(resolved_executable), *args]
    command_line = subprocess.list2cmdline(cmd)
    if sys.platform.startswith("win32"):
        if _is_running_with_admin_privileges():
            logger.info(
                "主程序具有管理员权限，使用管理员方式启动更新程序: %s", command_line
            )
            try:
                _start_windows_process_with_admin(
                    resolved_executable,
                    args,
                    working_dir=install_root,
                )
                return
            except (FileNotFoundError, PermissionError):
                raise
            except (OSError, RuntimeError, AttributeError) as exc:
                logger.warning("管理员方式启动更新程序失败，回退为普通启动: %s", exc)
    elif not sys.platform.startswith(("darwin", "linux")):
        raise NotImplementedError("Unsupported platform")
    logger.info("启动更新程序: %s", command_line)
    try:
        subprocess.Popen(cmd, cwd=str(install_root))
    except FileNotFoundError as e:
        raise FileNotFoundError(str(resolved_executable)) from e
    except PermissionError as e:
        raise PermissionError(str(resolved_executable)) from e
    except OSError as e:
        # Windows: WinError 2=找不到文件，WinError 5=拒绝访问
        winerror = getattr(e, "winerror", None)
        if winerror == 2:
            raise FileNotFoundError(str(resolved_executable)) from e
        if winerror == 5:
            raise PermissionError(str(resolved_executable)) from e
        raise


def install_pending(*, direct: bool):
    prepare_updater_runtime_copy(resolve_install_root())
    launch_updater_process(*([FLAG_DIRECT_RUN] if direct else []))
