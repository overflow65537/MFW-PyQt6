#   This file is part of MFW-ChainFlow Assistant.

#   MFW-ChainFlow Assistant is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as published
#   by the Free Software Foundation, either version 3 of the License,
#   or (at your option) any later version.

#   MFW-ChainFlow Assistant is distributed in the hope that it will be useful,
#   but WITHOUT ANY WARRANTY; without even the implied warranty
#   of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See
#   the GNU Affero General Public License for more details.

#   You should have received a copy of the GNU Affero General Public License
#   along with MFW-ChainFlow Assistant. If not, see <https://www.gnu.org/licenses/agpl-3.0.html>.

#   Contact: err.overflow@gmail.com
#   Copyright (C) 2024-2025  MFW-ChainFlow Assistant. All rights reserved.

# nuitka-project: --include-package=app.builtin_tasks
# nuitka-project: --include-package=sentry_sdk
# nuitka-project: --include-module=app.resources.app_rc

"""
MFW-ChainFlow Assistant
MFW-ChainFlow Assistant 启动文件
作者:overflow65537
"""

import os
import sys
import traceback

from app.utils.install_paths import (
    is_packed,
    resolve_install_anchor,
    resolve_install_root,
)
from app.utils.maafw_binary import configure_packed_maafw_binary_path


def _show_fatal_startup_error(exc_type, exc_value, exc_traceback) -> None:
    try:
        from app.utils.startup_dialog import StartupDialogManager

        StartupDialogManager().show_exception(
            exc_type, exc_value, exc_traceback, fatal=True
        )
    except Exception:  # noqa: BLE001 - Qt may be the component that failed to load
        print("程序启动失败。", file=sys.stderr)
        traceback.print_exception(exc_type, exc_value, exc_traceback, file=sys.stderr)


def main() -> int:
    # Resolve the standalone entry before changing directories or replacing argv.
    anchor = resolve_install_anchor()
    root = resolve_install_root(anchor)
    if is_packed():
        configure_packed_maafw_binary_path(root)
    role = sys.argv[1:2]
    if role == ["--agent-worker"]:
        from app.agent_worker import run_worker

        return run_worker(sys.argv[2:])

    os.chdir(root)
    if role == ["--cli"]:
        from app.cli import run_cli

        return run_cli(root, sys.argv[2:])

    try:
        from app.desktop_entry import run_desktop

        return run_desktop(anchor)
    except Exception:  # noqa: BLE001 - last-resort desktop startup reporting
        _show_fatal_startup_error(*sys.exc_info())
        return 1


if __name__ == "__main__":
    sys.exit(main())
