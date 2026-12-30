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


"""
MFW-ChainFlow Assistant
MFW-ChainFlow Assistant 信号总线
作者:overflow65537
"""
from PySide6.QtCore import Signal, QObject


class SignalBus(QObject):
    """Signal bus"""

    micaEnableChanged = Signal(bool)  # Mica效果开关信号

    # 主布局中的配置切换和选项切换
    change_task_flow = Signal(dict)  # 切换任务列表
    show_option = Signal(dict)  # 显示选项
    agent_info = Signal(dict)  # 智能体信息
    title_changed = Signal()  # 窗口标题改变
    background_image_changed = Signal(str)
    home_cover_image_changed = Signal(str)
    background_opacity_changed = Signal(int)

    # 显示 InfoBar 的请求
    info_bar_requested = Signal(str, str)  # (level, message)

    # Immediate update prompt from the legacy updater until Desktop takes over.
    focus_modal = Signal(str)
    log_zip_started = Signal()  # 日志打包开始
    log_zip_finished = Signal()  # 日志打包结束

    config_changed = Signal(str)  # (config_id)

    # 外部通知发送完成
    notice_finished = Signal(int, str)  # (result, send_func.__name__)

    # 由信息输出组件发射，外部模块处理
    request_log_zip = Signal()  # 请求生成日志压缩包

    hotkey_shortcuts_changed = Signal()

    # 服务协调器重新初始化
    coordinator_reinit_requested = Signal()

    # 多资源适配启用后通知主界面等组件初始化相关 UI
    multi_resource_adaptation_enabled = Signal()

    desktop_exit_requested = Signal()

    # 请求将任务页三栏布局恢复为默认 1:1:1
    task_interface_layout_reset_requested = Signal()

    # 开发调试：重新播放首次引导教程
    tutorial_replay_requested = Signal()


signalBus = SignalBus()
