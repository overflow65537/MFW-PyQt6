from collections import deque
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    ScrollArea,
    SegmentedWidget,
    qconfig,
)
from qfluentwidgets import (
    FluentIcon as FIF,
)

from app.desktop.coordinator import ServiceCoordinator
from app.presentation.options.form import FormViewModel
from app.presentation.options.panels import RuleViewModel
from app.utils.markdown_helper import remote_image_cache, render_markdown
from app.utils.rich_text_helper import apply_rich_text_html
from app.view.task_interface.animations.optionwidget import (
    DescriptionTransitionAnimator,
    OptionCard,
)
from app.view.task_interface.components.image_preview_dialog import ImagePreviewDialog
from app.view.task_interface.components.option_framework import (
    OptionFormWidget,
    RunRuleConfigWidget,
)
from app.view.task_interface.components.option_panels import (
    PostActionPanel,
    PreTaskPanel,
    ResourcePanel,
)
from app.view.task_interface.components.option_widget_mixin.controller_setting_mixin import (
    ControllerSettingWidget,
)
from app.view.task_interface.components.panel_splitter import (
    PANEL_SECTION_SPACING,
    panel_column_margins,
    splitter_handle_stylesheet,
)
from app.widget.visual import PanelCard, SectionIcon, SectionTitle


def setup_description_content_layout(layout: QVBoxLayout, content: BodyLabel) -> None:
    """把功能描述正文放进布局，并按换行后的实际高度撑开。

    不能对这个布局设置 AlignTop。富文本标签的 sizeHint 常常矮于
    heightForWidth；AlignTop 会把标签锁在 sizeHint 上，多出来的行被裁掉，
    滚动区域也滚不到这些内容。
    """
    content.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    layout.addWidget(content)
    layout.setAlignment(Qt.AlignmentFlag(0))


class OptionWidget(QWidget):
    _BATCH_SECONDS = 0.005

    def __init__(
        self,
        service_coordinator: ServiceCoordinator,
        parent=None,
    ):
        # 先调用QWidget的初始化
        self.service_coordinator = service_coordinator
        QWidget.__init__(self, parent)
        self.forms = FormViewModel(service_coordinator.options)
        self._rendering = None
        self._opened_target = None
        self._batch = None
        self._opened_task_id: str | None = None
        self._displayed_task_id: str | None = None

        # 初始化UI组件（需要先创建布局）
        self._init_ui()

        self._panel: QWidget | None = None
        self._description = None
        remote_image_cache.image_cached.connect(self._image_ready)
        self.rules = RuleViewModel(service_coordinator.options)
        self.run_rule_widget.config_changed.connect(self._on_run_rule_changed)

        # 监听由 ServiceCoordinator 转发的域状态事件
        service_coordinator.view_signals.options_loaded.connect(self._on_options_loaded)
        service_coordinator.view_signals.config_changed.connect(self._on_config_changed)

        self._editable = True

        # 初始化时隐藏描述区域
        self._toggle_description(visible=False, animate=False)

        # 初始化时检查运行状态并设置选项可用性
        self._update_options_enabled()

    def _init_ui(self):
        """初始化UI"""
        self.main_layout = QVBoxLayout(self)

        self.title_icon = SectionIcon(FIF.MENU, self)
        self.title_icon.setFixedSize(QSize(22, 22))
        self.title_widget = SectionTitle(self.tr("Options"))
        self.title_widget.setStyleSheet("font-size: 20px;")
        self.title_widget.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.title_row = QHBoxLayout()
        self.title_row.setSpacing(8)
        self.title_row.setContentsMargins(0, 0, 0, 0)
        self.title_row.addWidget(self.title_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title_row.addWidget(self.title_widget, 1, Qt.AlignmentFlag.AlignVCenter)

        # ==================== 选项区域 ==================== #
        # 创建选项卡片
        self.option_area_card = OptionCard()
        self.option_area_card.setClickEnabled(False)
        self.option_area_card.setBorderRadius(8)

        # 创建滚动区域
        self.option_area_widget = ScrollArea()
        self.option_area_widget.setWidgetResizable(
            True
        )  # 重要:允许内部widget自动调整大小
        # 禁用横向滚动
        self.option_area_widget.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.option_area_widget.enableTransparentBackground()
        # 设置透明无边框
        self.option_area_widget.setStyleSheet(
            "background-color: transparent; border: none;"
        )

        # 创建一个容器widget来承载布局
        option_container = QWidget()
        self.option_area_layout = QVBoxLayout(option_container)  # 将布局关联到容器
        self.option_area_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.option_area_layout.setContentsMargins(10, 10, 10, 10)  # 添加内边距

        # 堆叠页面：0 选项；1 运行规则
        self.option_stack = QStackedWidget()
        self.option_area_layout.addWidget(self.option_stack)

        # 选项页
        self.option_page = QWidget()
        self.option_page_layout = QVBoxLayout(self.option_page)
        self.option_page_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.option_page_layout.setContentsMargins(0, 0, 0, 0)

        # 创建新的选项表单组件
        self.option_form_widget = OptionFormWidget()
        self.option_page_layout.addWidget(self.option_form_widget)

        # 运行规则配置页
        self.run_rule_widget = RunRuleConfigWidget()
        run_rule_page = QWidget()
        run_rule_layout = QVBoxLayout(run_rule_page)
        run_rule_layout.setContentsMargins(0, 0, 0, 0)
        run_rule_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        run_rule_layout.addWidget(self.run_rule_widget)
        run_rule_layout.addStretch()

        self.option_stack.addWidget(self.option_page)
        self.option_stack.addWidget(run_rule_page)
        self.option_stack.setCurrentIndex(0)

        # 将容器widget设置到滚动区域
        self.option_area_widget.setWidget(option_container)
        # 初始化过渡动画器

        # 底部分段切换（固定在卡片底部，不随滚动）
        self.segmented_switcher = SegmentedWidget(self)
        self.segmented_switcher.addItem(routeKey="options", text=self.tr("Options"))
        self.segmented_switcher.addItem(routeKey="run_rule", text=self.tr("Run Rules"))
        self.segmented_switcher.currentItemChanged.connect(self._on_segmented_changed)
        self.segmented_switcher.setCurrentItem("options")
        # 初始化时隐藏，待任务加载后按需显示
        self.segmented_switcher.setVisible(False)

        # 创建一个垂直布局给卡片,然后将滚动区域和切换栏添加到这个布局中
        card_layout = QVBoxLayout()
        card_layout.addWidget(self.option_area_widget, 1)  # 滚动区域占满剩余空间
        card_layout.addWidget(
            self.segmented_switcher, 0, Qt.AlignmentFlag.AlignBottom
        )  # 切换栏固定在底部
        card_layout.setContentsMargins(10, 0, 10, 10)
        card_layout.setSpacing(5)
        self.option_area_card.setLayout(card_layout)

        # ==================== 描述区域 ==================== #
        # 创建描述标题（直接放在主布局中）
        self.description_title = SectionTitle(self.tr("Function Description"))
        self.description_title.setStyleSheet("font-size: 20px;")
        self.description_title.setAlignment(Qt.AlignmentFlag.AlignLeft)

        # 创建描述卡片
        self.description_area_card = PanelCard()
        self.description_area_card.setClickEnabled(False)
        self.description_area_card.setBorderRadius(8)

        # 正确的布局层次结构
        self.description_area_widget = (
            QWidget()
        )  # 使用普通Widget作为容器，而不是ScrollArea
        self.description_layout = QVBoxLayout(
            self.description_area_widget
        )  # 这个布局只属于widget
        self.description_layout.setContentsMargins(10, 10, 10, 10)  # 设置适当的边距

        # 描述内容区域
        self.description_content = BodyLabel()
        self.description_content.setWordWrap(True)
        apply_rich_text_html(
            self.description_content,
            "",
            on_image_link=self._on_image_link,
        )
        self.description_content.setContextMenuPolicy(
            Qt.ContextMenuPolicy.NoContextMenu
        )
        self.description_content.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        setup_description_content_layout(
            self.description_layout, self.description_content
        )

        # 创建滚动区域来包裹内容
        self.description_scroll_area = ScrollArea()
        self.description_scroll_area.setWidget(self.description_area_widget)
        self.description_scroll_area.setWidgetResizable(True)
        self.description_scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.description_scroll_area.enableTransparentBackground()
        self.description_scroll_area.setStyleSheet(
            "background-color: transparent; border: none;"
        )

        # 将滚动区域添加到卡片
        card_layout = QVBoxLayout(self.description_area_card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.addWidget(self.description_scroll_area)

        # ==================== 分割器 ==================== #
        # 创建垂直分割器，实现可调整比例功能
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setHandleWidth(6)
        self._apply_splitter_handle_style()
        qconfig.themeChanged.connect(self._apply_splitter_handle_style)
        qconfig.themeColorChanged.connect(self._apply_splitter_handle_style)

        # 创建选项区域容器（仅用于分割器）
        self.option_splitter_widget = QWidget()
        self.option_splitter_layout = QVBoxLayout(self.option_splitter_widget)
        self.option_splitter_layout.addWidget(self.option_area_card)
        self.option_splitter_layout.setContentsMargins(0, 0, 0, 0)

        # 创建描述区域容器（仅用于分割器）
        self.description_splitter_widget = QWidget()
        self.description_splitter_layout = QVBoxLayout(self.description_splitter_widget)
        self.description_splitter_layout.addWidget(self.description_title)
        self.description_splitter_layout.addWidget(self.description_area_card)
        # 设置占用比例
        self.description_splitter_layout.setStretch(0, 1)  # 标题占用1单位
        self.description_splitter_layout.setStretch(1, 99)  # 内容占用99单位
        self.description_splitter_layout.setContentsMargins(0, 0, 0, 0)

        # 添加到分割器
        self.splitter.addWidget(self.option_splitter_widget)  # 上方：选项区域
        self.splitter.addWidget(self.description_splitter_widget)  # 下方：描述区域

        # 设置初始比例
        self.splitter.setSizes([90, 10])  # 90% 和 10% 的初始比例
        self._description_animator = DescriptionTransitionAnimator(
            self.splitter,
            self.description_splitter_widget,
            content_widget=self.description_content,  # 传入内容控件用于计算实际高度
            max_ratio=0.5,  # 默认最大比例50%
            min_height=90,
        )

        # 添加到主布局
        self.main_layout.addLayout(self.title_row)  # 图标 + 标题
        self.main_layout.addWidget(self.splitter)  # 添加分割器
        # 添加主布局间距
        self.main_layout.setContentsMargins(*panel_column_margins("option"))
        self.main_layout.setSpacing(PANEL_SECTION_SPACING)

    # ==================== UI 辅助方法 ==================== #

    def _apply_splitter_handle_style(self) -> None:
        self.splitter.setStyleSheet(splitter_handle_stylesheet(Qt.Orientation.Vertical))

    def _on_segmented_changed(self, key: str) -> None:
        """通过分段控件切换主选项/运行规则页"""
        if key == "run_rule":
            self.option_stack.setCurrentIndex(1)
        else:
            self.option_stack.setCurrentIndex(0)

    def _set_run_rule_visible(self, visible: bool) -> None:
        """控制运行规则页显隐（资源/完成后任务隐藏）"""
        self.segmented_switcher.setVisible(visible)
        if not visible:
            # 只显示常规选项页
            self.option_stack.setCurrentIndex(0)
            self.segmented_switcher.setCurrentItem("options")
            self.run_rule_widget.set_config(None, emit=False)

    def _apply_run_rule_config(self):
        config, state = self.rules.load(self._rendering)
        self.run_rule_widget.set_config(config or None, emit=False)
        self.run_rule_widget.set_runtime_state(state, config)

    def _on_run_rule_changed(self, config: dict):
        binding = self.rules.binding
        if binding and not self.rules.save(config) and self.forms.current(binding):
            self._apply_run_rule_config()

    def set_description(self, description: str, has_options: bool = True):
        """设置描述内容

        :param description: 描述内容
        :param has_options: 是否有选项内容，用于确定公告最大占比
                           - True: 最大占比50%
                           - False: 最大占比100%
        """
        self._description = (self.forms.options.binding, description, has_options)
        # 处理 None 或空字符串
        if not description:
            description = ""

        # 如果description为空，隐藏描述区域
        if not description.strip():
            self.description_content.setText("")
            self._toggle_description(visible=False)
            return

        # 计算新的最大比例
        new_max_ratio = 0.5 if has_options else 1.0
        # 获取旧的最大比例来判断是否有变化
        self._description_animator.set_max_ratio(new_max_ratio)

        html = render_markdown(description, base_path=Path.cwd())

        # 检查公告是否已经展开
        was_expanded = self._description_animator.is_expanded()

        apply_rich_text_html(
            self.description_content,
            html,
            on_image_link=self._on_image_link,
        )

        if was_expanded:
            # 如果已经展开，直接平滑过渡到新高度（不收回再展开）
            # 如果比例发生了变化，强制播放动画
            self._description_animator.update_size()
        else:
            # 如果之前是隐藏的，正常展开
            # 如果没有选项（100%），强制从零开始动画，防止瞬间占满
            self._description_animator.expand()

    def _image_ready(self, url: str):
        if not self._description:
            return
        binding, text, has_options = self._description
        if text and url in text and self.forms.current(binding):
            self.set_description(text, has_options)

    def _toggle_description(
        self, visible: bool | None = None, animate: bool = True
    ) -> None:
        """切换描述区域的显示/隐藏
        visible: True显示，False隐藏，None切换当前状态
        """
        if visible is None:
            # 切换当前状态
            visible = not self._description_animator.is_expanded()

        if visible:
            if animate:
                self._description_animator.expand()
            else:
                self._description_animator.set_visible_immediate(True)
        else:
            if animate:
                self._description_animator.collapse()
            else:
                self._description_animator.set_visible_immediate(False)

    def _on_image_link(self, link: str):
        """处理图片链接点击（image: 协议）。"""
        image_path = link[6:]
        dialog = ImagePreviewDialog(image_path, self)
        dialog.exec()

    # ==================== 公共方法 ====================

    def reset(self, animate: bool = False):
        """重置选项区域和描述区域"""
        self._opened_task_id = None
        self._opened_target = None
        self._rendering = None
        self.rules.binding = None
        self._description = None
        self._clear_options()
        self.description_content.setText("")
        self._toggle_description(visible=False, animate=animate)
        self.segmented_switcher.setCurrentItem("options")
        self.segmented_switcher.setVisible(False)
        self.option_stack.setCurrentIndex(0)
        self.run_rule_widget.set_config(None, emit=False)
        # 显示选项区域，因为已经专门的方法清除选项
        self.option_splitter_widget.show()

        self._update_options_enabled()

    def _on_config_changed(self, config_id: str):
        """配置切换时清除选项面板"""
        # 清除选项和当前选中的任务选项
        self.reset()

    def set_title(self, title: str):
        """设置标题"""
        self.title_widget.setText(title)

    def _clear_options(self):
        self._batch = None
        self.option_area_card.reset_feedback()
        self._displayed_task_id = None
        self.option_form_widget.clear()
        if self._panel is not None:
            self.option_page_layout.removeWidget(self._panel)
            self._panel.hide()
            self._panel.deleteLater()
            self._panel = None
        self.option_page_layout.update()
        self.updateGeometry()

    def on_task_opened(self, task_id: str):
        # 点击释放可能发生在动画完成之前或之后，两种顺序都要处理。
        self._opened_task_id = task_id
        self._opened_target = self.forms.options.binding
        self._acknowledge_displayed_options()

    def _acknowledge_displayed_options(self):
        task_id = self._opened_task_id
        if (
            task_id
            and self._rendering is not None
            and self._opened_target is not None
            and self._opened_target == self._rendering
            and self.forms.current(self._rendering)
            and task_id == self._displayed_task_id
            and task_id == self.service_coordinator.options.current_task_id
            and self.option_form_widget.isVisible()
            and self.option_form_widget.option_items
        ):
            visible = self.service_coordinator.options.get_visible_unread_options(
                task_id
            )
            self.service_coordinator.tasks.mark_options_read(
                self._opened_target.editor, task_id, visible
            )

    def _render_task(self, state, started):
        if not state.has_fields:
            return
        form = self.option_form_widget
        form.form_structure = state.structure
        fields = deque(
            (key, spec)
            for key, spec in state.structure.items()
            if key != "description" and isinstance(spec, dict)
        )
        self._batch = fields
        submit = self._field_submitter(state.binding)

        def render_batch():
            if fields is not self._batch or not self.forms.current(state.binding):
                return
            deadline = monotonic() + self._BATCH_SECONDS
            while fields:
                key, spec = fields.popleft()
                form.append_field(key, spec, state.values, submit)
                if len(form.option_items) == 1:
                    self.option_area_card.present()
                if fields and monotonic() >= deadline:
                    if self.option_area_card.loading.started is None:
                        self.option_area_card.loading.begin(started)
                    self._continue_render(render_batch)
                    return
            self._batch = None
            self.option_area_card.loading.end()
            self._displayed_task_id = state.binding.task_id
            if self._opened_target == state.binding:
                # The layout posts a show event when the last field is inserted.
                self._continue_render(lambda: self._confirm_visible(state.binding))

        render_batch()

    def _confirm_visible(self, binding):
        if self._rendering == binding == self._opened_target:
            self._acknowledge_displayed_options()

    def _continue_render(self, callback):
        QTimer.singleShot(0, self, callback)

    def _render_panel(self, state):
        options = self.service_coordinator.options
        if state.kind == "resource":
            panel = ResourcePanel(options, state, self.set_description)
        elif state.kind == "controller":
            panel = ControllerSettingWidget(self.service_coordinator)
            panel.description_changed.connect(self.set_description)
            panel.create_settings()
        elif state.kind == "post_action":
            panel = PostActionPanel(options, self.service_coordinator.configs, state)
        else:
            panel = PreTaskPanel(options, state)
        self._panel = panel
        self.option_page_layout.addWidget(panel)

        self.option_area_card.present()

    def _field_submitter(self, binding):
        def submit(field, value):
            saved = self.forms.edit(binding, field, value)
            if saved and field.kind in ("combobox", "switch", "checkbox"):
                self._acknowledge_displayed_options()
            return saved

        return submit

    def _on_options_loaded(self):
        started = monotonic()
        state = self.forms.snapshot()
        if not state.binding.task_id:
            self.reset()
            return
        if self._opened_task_id != state.binding.task_id:
            self._opened_task_id = None
        self._clear_options()
        self._rendering = state.binding
        self._description_animator.begin_selection()
        self.option_area_card.show()
        if state.kind in ("controller", "resource", "post_action", "pretask"):
            self.rules.binding = None
            self._set_run_rule_visible(False)
            self.set_description(state.description, has_options=True)
            self._render_panel(state)
            return
        self.set_description(state.description, has_options=state.has_fields)
        self.segmented_switcher.setVisible(state.has_fields)
        self._apply_run_rule_config()
        self.option_stack.setCurrentIndex(0 if state.has_fields else 1)
        self.segmented_switcher.setCurrentItem(
            "options" if state.has_fields else "run_rule"
        )
        self._update_options_enabled()
        self._render_task(state, started)

    def set_editable(self, editable: bool):
        self._editable = editable
        self._update_options_enabled()

    def _update_options_enabled(self):
        # Qt preserves each child's own disabled flag when its parent is locked.
        # Keep scrolling and reading the description available during a run.
        self.option_stack.setEnabled(self._editable)
