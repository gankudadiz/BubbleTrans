#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BubbleTrans - 设置对话框模块

本模块实现了应用程序的设置界面，用于配置LLM API的相关参数。

主要功能：
1. API密钥配置 - 输入API密钥
2. 服务器地址配置 - 设置API服务器地址
3. 模型选择 - 选择使用的LLM模型
4. Vision模式开关 - 启用/禁用图片识别功能
5. 连接测试 - 测试API配置是否正确
6. 模型历史记录 - 记住成功使用的模型

支持的API服务：
- OpenRouter（默认）
- OpenAI官方API
- 兼容OpenAI API格式的其他服务
"""

# ============================================================================
# PyQt6 框架导入
# ============================================================================
from PyQt6.QtWidgets import (
    QDialog,           # 对话框基类
    QVBoxLayout,       # 垂直布局
    QHBoxLayout,       # 水平布局
    QFormLayout,       # 表单布局（标签-输入框对）
    QLineEdit,         # 单行文本输入框
    QDialogButtonBox,  # 按钮盒（确定/取消等）
    QCheckBox,         # 复选框
    QLabel,            # 标签
    QMessageBox,       # 消息对话框
    QPushButton,       # 按钮
    QInputDialog,      # 输入对话框（新建档案命名）
    QApplication,      # 应用程序对象
    QTextEdit,         # 多行文本编辑框
    QComboBox,         # 下拉选择框
    QGroupBox,         # 分组框
    QSpinBox           # 数字调节框
)
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtCore import QUrl

# ============================================================================
# 项目内部模块导入
# ============================================================================
from engine.llm import llm_engine  # LLM引擎实例
from utils.config import save_config, load_config  # 配置保存/加载函数


# ============================================================================
# DebugDialog 类 - 调试信息对话框
# ============================================================================
# 用于显示详细的连接测试失败信息
# 当API连接失败时，展示所有调试信息帮助用户排查问题
# ============================================================================
class DebugDialog(QDialog):
    """
    调试信息对话框
    
    显示详细的错误信息和调试数据，用于排查API连接问题
    
    功能：
    - 显示错误标题和信息
    - 显示完整的调试日志
    - 只读文本编辑框
    - 关闭按钮
    """
    
    def __init__(self, title, message, parent=None):
        """
        初始化调试对话框
        
        参数:
            title: 对话框标题
            message: 要显示的调试信息
            parent: 父窗口
        """
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(600, 400)  # 设置对话框大小
        
        # 创建垂直布局
        layout = QVBoxLayout(self)
        
        # 创建只读文本编辑框
        text_edit = QTextEdit()
        text_edit.setPlainText(message)
        text_edit.setReadOnly(True)
        layout.addWidget(text_edit)
        
        # 添加关闭按钮
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


# ============================================================================
# SettingsDialog 类 - 设置对话框
# ============================================================================
# 应用程序的设置界面，用于配置LLM API
#
# 布局结构：
# ┌─────────────────────────────────────┐
# │ Settings                          │
# ├─────────────────────────────────────┤
# │ API Key:     [****************]     │
# │ Base URL:    [https://...]      │
# │ Model Name:  [google/...     ▼]   │
# │             [x] Enable Vision      │
# │                                     │
# │ Note: ...                          │
# │          [Test Connection]         │
# │                [OK] [Cancel]        │
# └─────────────────────────────────────┘
# ============================================================================
class SettingsDialog(QDialog):
    """
    设置对话框 - 配置LLM API参数
    
    功能：
    - 输入和保存API密钥
    - 设置API服务器地址
    - 选择或输入模型名称
    - 启用/禁用Vision模式
    - 测试连接
    - 记录成功使用的模型
    
    使用流程：
    1. 打开设置对话框
    2. 填写API密钥、地址、模型
    3. 可选：点击"Test Connection"测试
    4. 点击"OK"保存设置
    """
    
    def __init__(self, parent=None):
        """
        初始化设置对话框
        
        参数:
            parent: 父窗口
        """
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(560, 720)
        # 未落盘的草稿档案名（None 表示当前没有草稿）
        # 草稿只存在于本对话框内存中：不写 config.json、不改动引擎激活档案
        self._draft_profile_name = None
        self.init_ui()
    
    # ===================== 模型历史记录管理 =====================
    
    def _load_successful_models(self):
        """
        加载成功使用的模型列表
        
        从配置文件中读取之前成功连接的模型列表
        
        返回:
            list: 模型名称列表，按使用频率排序
        """
        config = load_config()
        models = config.get("successful_models", [])
        
        if not isinstance(models, list):
            return []
        
        # 去重和清理
        cleaned = []
        seen = set()
        for item in models:
            if not isinstance(item, str):
                continue
            value = item.strip()
            if not value or value in seen:
                continue
            seen.add(value)
            cleaned.append(value)
        
        return cleaned
    
    def _save_successful_model(self, model: str):
        """
        保存成功的模型到历史记录
        
        将成功连接的模型添加到历史列表顶部
        
        参数:
            model: 模型名称
        """
        model = (model or "").strip()
        if not model:
            return
        
        models = self._load_successful_models()
        
        # 移除已存在的同名模型（稍后添加到顶部）
        models = [m for m in models if m != model]
        
        # 添加到顶部
        models.insert(0, model)
        
        # 只保留最近的30个
        models = models[:30]
        
        # 保存到配置
        save_config({"successful_models": models})
        
        # 更新下拉框
        if hasattr(self, "model_combo") and self.model_combo is not None:
            existing = set(self.model_combo.itemText(i) for i in range(self.model_combo.count()))
            if model not in existing:
                self.model_combo.insertItem(0, model)
            self.model_combo.setCurrentText(model)
    
    # ===================== UI初始化 =====================
    
    def init_ui(self):
        """
        初始化用户界面
        
        创建所有UI组件：
        - 表单布局（API Key、Base URL、Model）
        - Vision模式复选框
        - 提示信息
        - 测试按钮
        - 确定/取消按钮
        """
        # 主布局
        layout = QVBoxLayout(self)
        
        # ===== 配置档案选择器 =====
        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel("配置档案:"))
        self.profile_combo = QComboBox()
        self.profile_combo.currentTextChanged.connect(self._on_profile_changed)
        profile_row.addWidget(self.profile_combo, 1)
        
        self.btn_new_profile = QPushButton("新建")
        self.btn_new_profile.clicked.connect(self._new_profile)
        profile_row.addWidget(self.btn_new_profile)
        
        self.btn_del_profile = QPushButton("删除")
        self.btn_del_profile.clicked.connect(self._delete_profile)
        profile_row.addWidget(self.btn_del_profile)
        layout.addLayout(profile_row)
        
        # ===== 表单布局（标签-输入框对） =====
        form = QFormLayout()
        
        self._refresh_profile_list()  # 填充档案列表
        
        # ===== API 协议选择下拉框 =====
        self.protocol_combo = QComboBox()
        self.protocol_combo.addItems(["OpenAI Compatible", "Anthropic Compatible"])
        current_proto = getattr(llm_engine, 'protocol', 'openai')
        if current_proto == "anthropic":
            self.protocol_combo.setCurrentText("Anthropic Compatible")
        else:
            self.protocol_combo.setCurrentText("OpenAI Compatible")

        # ===== API密钥输入框 =====
        self.api_key_edit = QLineEdit(llm_engine.api_key)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        # 密码模式显示为圆点，保护API密钥
        
        # ===== Base URL输入框 =====
        self.base_url_edit = QLineEdit(llm_engine.base_url)
        self.base_url_edit.setPlaceholderText("https://api.openai.com/v1")
        
        # ===== 模型选择下拉框 =====
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)  # 允许用户输入自定义模型
        
        # 加载历史记录
        successful_models = self._load_successful_models()
        if successful_models:
            self.model_combo.addItems(successful_models)
        
        # 设置当前模型
        self.model_combo.setCurrentText(llm_engine.model)
        if self.model_combo.lineEdit():
            self.model_combo.lineEdit().setPlaceholderText("google/gemini-2.0-flash-001")
        
        # ===== Vision模式复选框 =====
        self.vision_check = QCheckBox("Enable Vision (Send Image to LLM)")
        self.vision_check.setChecked(True)   # 始终勾选
        self.vision_check.setEnabled(False)  # 禁用，不可取消
        self.vision_check.setToolTip("v2.0 纯多模态架构，Vision 始终启用")

        # ===== 深度思考控制复选框 =====
        self.disable_thinking_check = QCheckBox("关闭深度思考 / 思维链 (Disable Reasoning / Thinking)")
        self.disable_thinking_check.setChecked(getattr(llm_engine, 'disable_thinking', True))
        self.disable_thinking_check.setToolTip("针对支持思维链的模型（如 Claude 3.7、DeepSeek-R1、MiMo 等），关闭内部思考以大幅提高响应速度")
        
        # ===== 添加到表单 =====
        form.addRow("API Protocol:", self.protocol_combo)
        form.addRow("API Key:", self.api_key_edit)
        form.addRow("Base URL:", self.base_url_edit)
        form.addRow("Model Name:", self.model_combo)
        form.addRow("", self.vision_check)
        form.addRow("", self.disable_thinking_check)
        
        # ===== 目标语言下拉框 =====
        self.lang_combo = QComboBox()
        self.lang_combo.addItems(["简体中文", "繁體中文", "日本語", "한국어", "English", "Français"])
        # 从引擎读取当前语言
        current_lang = getattr(llm_engine, 'target_lang', '简体中文')
        idx = self.lang_combo.findText(current_lang)
        if idx >= 0:
            self.lang_combo.setCurrentIndex(idx)
        form.addRow("目标语言:", self.lang_combo)

        # ===== 通顺重写（中文第二遍） =====
        config = load_config()
        self.fluency_rewrite_check = QCheckBox("通顺重写：看懂原文后，用中文重新说一遍（推荐）")
        self.fluency_rewrite_check.setChecked(bool(config.get("fluency_rewrite_enabled", False)))
        self.fluency_rewrite_check.setToolTip(
            "仅简体中文生效。第一遍仍由多模态模型识别并翻译、定位；"
            "第二遍按英文原文重写成自然台词，中文初译只作词义核对，不照搬句式。会增加一次纯文本 API 调用；"
            "重写失败或段数对不上时自动保留第一遍译文。"
        )
        form.addRow("", self.fluency_rewrite_check)

        self.fluency_rewrite_glossary_edit = QLineEdit(str(config.get("fluency_rewrite_glossary", "") or ""))
        self.fluency_rewrite_glossary_edit.setPlaceholderText("可选：固定译名，用分号隔开。例：方舟M Ark M；哈维 Harvey")
        self.fluency_rewrite_glossary_edit.setToolTip(
            "跨页固定的人名、地名、组织名，也可写容易译错的普通词。填写后优先于每页初译备注；留空时自动参考初译备注。"
        )
        form.addRow("通顺重写译名:", self.fluency_rewrite_glossary_edit)
        
        # ===== 预翻译设置 =====
        self.prefetch_check = QCheckBox("翻页时自动预翻译")
        self.prefetch_check.setChecked(config.get("prefetch_enabled", False))
        form.addRow("", self.prefetch_check)

        self.prefetch_count_combo = QComboBox()
        self.prefetch_count_combo.addItems(["1", "3", "5"])
        self.prefetch_count_combo.setCurrentText(str(config.get("prefetch_count", 3)))
        form.addRow("预翻译页数:", self.prefetch_count_combo)

        self.prefetch_concurrent_combo = QComboBox()
        self.prefetch_concurrent_combo.addItems(["1", "2", "3"])
        self.prefetch_concurrent_combo.setCurrentText(str(config.get("prefetch_concurrent", 2)))
        form.addRow("并发数:", self.prefetch_concurrent_combo)
        
        layout.addLayout(form)

        # ===== 图上译文 / Overlay =====
        overlay_group = QGroupBox("图上译文 / Overlay")
        overlay_layout = QVBoxLayout(overlay_group)
        overlay_form = QFormLayout()

        self.overlay_check = QCheckBox("在漫画上覆盖显示译文（图上译文）")
        self.overlay_check.setChecked(bool(config.get("overlay_enabled", True)))
        self.overlay_check.setToolTip("仅控制遮罩显示；翻译始终生成并缓存位置，重新开启无需重新翻译")
        overlay_form.addRow("", self.overlay_check)

        self.overlay_font_spin = QSpinBox()
        self.overlay_font_spin.setRange(20, 80)
        self.overlay_font_spin.setSuffix(" px")
        self.overlay_font_spin.setValue(int(config.get("overlay_font_px", 40) or 40))
        self.overlay_font_spin.setToolTip("参考页高 3057px 下的字号；实际字号会按页面高度缩放")
        overlay_form.addRow("字号:", self.overlay_font_spin)

        self.overlay_min_font_spin = QSpinBox()
        self.overlay_min_font_spin.setRange(6, 30)
        self.overlay_min_font_spin.setSuffix(" px")
        self.overlay_min_font_spin.setValue(int(config.get("overlay_min_font_px", 10) or 10))
        overlay_form.addRow("最小字号:", self.overlay_min_font_spin)

        self.overlay_card_combo = QComboBox()
        self.overlay_card_combo.addItem("文字大小（推荐，少遮挡）", "text")
        self.overlay_card_combo.addItem("原文字框（覆盖更完整）", "bbox")
        card_size = str(config.get("overlay_card_size", "text") or "text")
        card_index = self.overlay_card_combo.findData(card_size)
        self.overlay_card_combo.setCurrentIndex(card_index if card_index >= 0 else 0)
        overlay_form.addRow("卡片:", self.overlay_card_combo)

        self.overlay_font_ref_combo = QComboBox()
        self.overlay_font_ref_combo.addItem("页面高度（推荐）", "height")
        self.overlay_font_ref_combo.addItem("页面短边", "short-side")
        font_ref = str(config.get("overlay_font_reference", "height") or "height")
        ref_index = self.overlay_font_ref_combo.findData(font_ref)
        self.overlay_font_ref_combo.setCurrentIndex(ref_index if ref_index >= 0 else 0)
        overlay_form.addRow("字号基准:", self.overlay_font_ref_combo)

        self.long_context_check = QCheckBox("模型支持长上下文（1M）")
        self.long_context_check.setChecked(bool(config.get("supports_long_context", False)))
        self.long_context_check.setToolTip("启用后批量翻译会带入更多前页剧情；不会改变图片分辨率和 OCR 方式")
        overlay_form.addRow("", self.long_context_check)

        overlay_layout.addLayout(overlay_form)
        overlay_hint = QLabel("字号按页面高度缩放；40px 对应 3057px 高的页面。")
        overlay_hint.setStyleSheet("color: gray; font-size: 10px;")
        overlay_layout.addWidget(overlay_hint)
        layout.addWidget(overlay_group)

        # ===== 提示信息 =====
        hint = QLabel("v2.0 纯多模态架构，所有翻译均通过图片+LLM完成")
        hint.setStyleSheet("color: gray; font-size: 10px;")
        layout.addWidget(hint)
        
        # ===== 测试按钮 =====
        self.test_btn = QPushButton("Test Connection")
        self.test_btn.clicked.connect(self.test_connection)
        layout.addWidget(self.test_btn)

        # ===== 存储与缓存 (v3.2.0) =====
        storage_group = QGroupBox("存储与缓存 / Storage & Cache")
        storage_layout = QVBoxLayout(storage_group)

        storage_form = QFormLayout()
        self.lbl_archive_cache = QLabel("计算中...")
        self.lbl_translation_cache = QLabel("计算中...")
        storage_form.addRow("压缩包图片缓存:", self.lbl_archive_cache)
        storage_form.addRow("翻译数据记录:", self.lbl_translation_cache)
        storage_layout.addLayout(storage_form)

        btn_storage_row = QHBoxLayout()
        self.btn_clear_archive_cache = QPushButton("清空图片缓存")
        self.btn_clear_archive_cache.setToolTip("仅清理已解压的图片，不影响原漫画和翻译记录")
        self.btn_clear_archive_cache.clicked.connect(self._on_clear_archive_cache)
        btn_storage_row.addWidget(self.btn_clear_archive_cache)

        self.btn_open_cache_folder = QPushButton("打开缓存文件夹")
        self.btn_open_cache_folder.setToolTip("在系统文件管理器中打开本地 cache/ 目录")
        self.btn_open_cache_folder.clicked.connect(self._on_open_cache_folder)
        btn_storage_row.addWidget(self.btn_open_cache_folder)

        storage_layout.addLayout(btn_storage_row)
        layout.addWidget(storage_group)

        # 初始加载存储统计信息
        self._refresh_storage_stats()
        
        # ===== 确定/取消按钮 =====
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.save_settings)  # 确定：保存设置
        buttons.rejected.connect(self.reject)         # 取消：关闭对话框
        layout.addWidget(buttons)
    
    # ===================== 功能方法 =====================
    
    def showEvent(self, event):
        """窗口显示时刷新最新存储容量统计"""
        super().showEvent(event)
        self._refresh_storage_stats()

    def _refresh_storage_stats(self):
        """刷新存储与缓存容量信息"""
        try:
            from utils import archive
            stats = archive.get_storage_stats()
            arc_text = f"{stats['archive_human']}（共 {stats['archive_count']} 本漫画）"
            trans_text = f"{stats['translation_count']} 条记录（{stats['translation_human']}）"
            self.lbl_archive_cache.setText(arc_text)
            self.lbl_translation_cache.setText(trans_text)
        except Exception as e:
            self.lbl_archive_cache.setText("读取失败")
            self.lbl_translation_cache.setText("读取失败")

    def _on_clear_archive_cache(self):
        """清空压缩包图片缓存"""
        reply = QMessageBox.question(
            self,
            "确认清理",
            "确定要清空压缩包图片缓存吗？\n\n"
            "• 当前正在阅读的漫画图片会自动保留，不受影响\n"
            "• 原漫画压缩包完好无损\n"
            "• 已有的翻译文本数据库会完整保留",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            from utils import archive
            active_source = None
            if self.parent() and hasattr(self.parent(), "file_browser"):
                active_source = self.parent().file_browser.current_source_path
            freed = archive.clear_all_archive_cache(keep_active_path=active_source)
            self._refresh_storage_stats()
            QMessageBox.information(
                self, "清理完成",
                f"已成功释放 {archive.format_bytes(freed)} 磁盘空间。"
            )

    def _on_open_cache_folder(self):
        """在系统文件管理器中打开本地 cache/ 目录"""
        from utils.paths import get_project_cache_dir
        cache_dir = get_project_cache_dir()
        QDesktopServices.openUrl(QUrl.fromLocalFile(cache_dir))

    def _draft_item_text(self):
        """草稿档案在下拉框中的哨兵文案"""
        return f"{self._draft_profile_name}（未保存）"

    def _is_draft_item(self, name):
        """判断下拉框当前项是否为草稿哨兵项"""
        return bool(self._draft_profile_name) and name == self._draft_item_text()

    def _refresh_profile_list(self, select=None):
        """刷新档案下拉列表

        参数:
            select: 需要选中的档案名；为 None 时选中当前激活档案
        """
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        profiles = llm_engine.get_profiles()
        for name in sorted(profiles.keys()):
            self.profile_combo.addItem(name)
        # 草稿档案（尚未落盘）作为末位哨兵项存在，便于用户看到当前正在新建什么
        if self._draft_profile_name:
            self.profile_combo.addItem(self._draft_item_text())
        if select:
            target = select
        elif self._draft_profile_name:
            target = self._draft_item_text()
        else:
            target = llm_engine.active_profile
        idx = self.profile_combo.findText(target)
        if idx >= 0:
            self.profile_combo.setCurrentIndex(idx)
        self.profile_combo.blockSignals(False)
        # 至少保留一个已落盘档案；草稿态下不允许删除
        self.btn_del_profile.setEnabled(len(profiles) > 1 and not self._draft_profile_name)

    def _clear_profile_form(self):
        """清空档案表单，进入新建档案的空白状态

        只清空「档案级」字段；目标语言、预翻译等属于全局设置，保持不变。
        """
        self.api_key_edit.setText("")
        self.base_url_edit.setText("")
        self.model_combo.setCurrentText("")
        self.protocol_combo.setCurrentText("OpenAI Compatible")
        self.disable_thinking_check.setChecked(True)

    def _draft_has_input(self):
        """草稿表单里是否已经填了内容"""
        return bool(
            self.api_key_edit.text().strip()
            or self.base_url_edit.text().strip()
            or self.model_combo.currentText().strip()
        )

    def _confirm_discard_draft(self):
        """切换离开草稿前的确认；返回 True 表示允许丢弃草稿"""
        if not self._draft_profile_name or not self._draft_has_input():
            return True
        reply = QMessageBox.question(
            self, "放弃未保存的档案",
            f"新档案「{self._draft_profile_name}」尚未保存，继续操作将丢弃已填写的内容。\n\n确定放弃吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def _discard_draft(self):
        """丢弃草稿档案并回填当前激活档案（草稿未落盘，故无磁盘操作）"""
        if not self._draft_profile_name:
            return
        self._draft_profile_name = None
        self._refresh_profile_list()
        self._on_profile_changed(self.profile_combo.currentText())

    def _on_profile_changed(self, name):
        """切换档案时回填对应配置"""
        if not name:
            return
        # 草稿档案尚未落盘，表单内容即为草稿本身，不做回填
        if self._is_draft_item(name):
            return
        # 从草稿切换到已落盘档案：先确认是否放弃草稿
        if self._draft_profile_name:
            if not self._confirm_discard_draft():
                self._refresh_profile_list(select=self._draft_item_text())
                return
            self._draft_profile_name = None
            # 重建列表以移除草稿哨兵项，并选中用户刚选择的档案
            self._refresh_profile_list(select=name)

        profiles = llm_engine.get_profiles()
        profile = profiles.get(name, {})
        proto = profile.get("protocol", "openai")
        if proto == "anthropic":
            self.protocol_combo.setCurrentText("Anthropic Compatible")
        else:
            self.protocol_combo.setCurrentText("OpenAI Compatible")
        self.api_key_edit.setText(profile.get("api_key", ""))
        self.base_url_edit.setText(profile.get("base_url", ""))
        self.model_combo.setCurrentText(profile.get("model", ""))
        self.disable_thinking_check.setChecked(profile.get("disable_thinking", True))
    
    def _new_profile(self):
        """新建配置档案：进入「空表单草稿态」

        与旧实现的关键差异：
        - 不再把当前表单内容复制成新档案（旧实现会在 config.json 里留下旧 Provider 的副本）
        - 不写 config.json、不切换引擎激活档案；只有点「确定」才真正落盘
        - 重名直接拦截，绝不覆盖已有档案
        """
        name, ok = QInputDialog.getText(self, "新建档案", "档案名称:")
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in llm_engine.get_profiles():
            QMessageBox.warning(
                self, "档案已存在",
                f"配置档案「{name}」已存在，不会覆盖它。\n\n"
                "如需修改该档案，请直接在上方下拉框中选择；\n"
                "换一个名称即可继续新建。",
            )
            return
        # 已有草稿时，先确认是否放弃旧草稿
        if self._draft_profile_name and not self._confirm_discard_draft():
            return
        self._draft_profile_name = name
        self._clear_profile_form()
        self._refresh_profile_list(select=self._draft_item_text())
    
    def _delete_profile(self):
        """删除当前档案（草稿态下不可用）"""
        if self._draft_profile_name:
            return
        name = self.profile_combo.currentText()
        if not name:
            return
        reply = QMessageBox.question(
            self, "确认删除", f"确定要删除配置档案「{name}」吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        llm_engine.delete_profile(name)
        self._refresh_profile_list()
        # 重新加载当前档案
        self._on_profile_changed(self.profile_combo.currentText())
    
    def test_connection(self):
        """
        测试API连接
        
        调用LLM引擎的测试功能，验证API配置是否正确
        
        测试流程：
        1. 获取输入的API参数与协议
        2. 禁用测试按钮，防止重复点击
        3. 调用llm_engine.test_connection()
        4. 成功：保存模型到历史记录，显示成功消息
        5. 失败：显示详细的调试信息对话框
        """
        # 获取输入
        api_key = self.api_key_edit.text().strip()
        base_url = self.base_url_edit.text().strip()
        model = self.model_combo.currentText().strip()
        disable_thinking = self.disable_thinking_check.isChecked()
        proto = "anthropic" if self.protocol_combo.currentText() == "Anthropic Compatible" else "openai"
        
        # 验证输入
        if not api_key:
            QMessageBox.warning(self, "Warning", "Please enter API Key first.")
            return
        
        # 禁用按钮并更新文本
        self.test_btn.setEnabled(False)
        self.test_btn.setText("Testing...")
        
        # 强制刷新UI
        QApplication.processEvents()
        
        # 执行测试
        success, message = llm_engine.test_connection(
            api_key, base_url, model,
            disable_thinking=disable_thinking,
            protocol=proto
        )
        
        # 恢复按钮状态
        self.test_btn.setEnabled(True)
        self.test_btn.setText("Test Connection")
        
        # 处理结果
        if success:
            # 成功：保存模型到历史
            self._save_successful_model(model)
            QMessageBox.information(self, "Success", "Connection Verified!")
        else:
            # 失败：显示调试信息
            dlg = DebugDialog("Connection Failed - Debug Info", message, self)
            dlg.exec()
    
    def save_settings(self):
        """
        保存设置
        
        获取输入框中的值，配置LLM引擎并保存到配置文件
        """
        api_key = self.api_key_edit.text().strip()
        
        # 验证API密钥
        if not api_key:
            QMessageBox.warning(self, "Warning", "API Key is empty!")
            return
        
        # 目标档案：草稿态写入草稿名，否则更新下拉框选中的既有档案
        is_draft = bool(self._draft_profile_name)
        profile_name = (self._draft_profile_name or self.profile_combo.currentText()).strip()
        # 防御：落盘前再查一次重名（草稿名与本就在其它地方新增的档案撞名）
        if is_draft and profile_name in llm_engine.get_profiles():
            reply = QMessageBox.question(
                self, "档案已存在",
                f"配置档案「{profile_name}」已存在，确定要覆盖它吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        base_url = self.base_url_edit.text().strip()
        model = self.model_combo.currentText().strip()
        disable_thinking = self.disable_thinking_check.isChecked()
        proto = "anthropic" if self.protocol_combo.currentText() == "Anthropic Compatible" else "openai"
        
        # 配置LLM引擎
        llm_engine.configure(
            api_key=api_key, base_url=base_url, model=model,
            disable_thinking=disable_thinking,
            protocol=proto
        )
        llm_engine.target_lang = self.lang_combo.currentText().strip()
        llm_engine.use_vision = True
        llm_engine.overlay_enabled = self.overlay_check.isChecked()
        llm_engine.overlay_font_px = self.overlay_font_spin.value()
        llm_engine.overlay_font_reference_height = 3057
        llm_engine.overlay_min_font_px = self.overlay_min_font_spin.value()
        llm_engine.overlay_card_size = self.overlay_card_combo.currentData()
        llm_engine.overlay_font_reference = self.overlay_font_ref_combo.currentData()
        llm_engine.supports_long_context = self.long_context_check.isChecked()
        llm_engine.fluency_rewrite_enabled = self.fluency_rewrite_check.isChecked()
        llm_engine.fluency_rewrite_glossary = self.fluency_rewrite_glossary_edit.text().strip()
        
        # 保存到当前档案
        llm_engine.save_profile(
            profile_name, api_key, base_url, model,
            disable_thinking=disable_thinking,
            protocol=proto
        )
        # 保存通用设置
        save_config({
            "target_lang": llm_engine.target_lang,
            "use_vision": True,
            "disable_thinking": disable_thinking,
            "prefetch_enabled": self.prefetch_check.isChecked(),
            "prefetch_count": int(self.prefetch_count_combo.currentText()),
            "prefetch_concurrent": int(self.prefetch_concurrent_combo.currentText()),
            "overlay_enabled": self.overlay_check.isChecked(),
            "overlay_font_px": self.overlay_font_spin.value(),
            "overlay_font_reference_height": 3057,
            "overlay_min_font_px": self.overlay_min_font_spin.value(),
            "overlay_card_size": self.overlay_card_combo.currentData(),
            "overlay_font_reference": self.overlay_font_ref_combo.currentData(),
            "supports_long_context": self.long_context_check.isChecked(),
            "fluency_rewrite_enabled": self.fluency_rewrite_check.isChecked(),
            "fluency_rewrite_glossary": self.fluency_rewrite_glossary_edit.text().strip(),
        })
        # 如果切换了档案，同步激活。放在通用设置落盘之后，避免 _load_from_config
        # 把刚设置的语言、通顺重写等选项读回旧值。
        if profile_name != llm_engine.active_profile:
            llm_engine.switch_profile(profile_name)
        
        # 保存成功后结束草稿态（草稿此刻已落盘为正式档案）
        self._draft_profile_name = None

        # 关闭对话框
        self.accept()

    def reject(self):
        """取消 / 关闭窗口 / Esc：丢弃未落盘的草稿档案

        草稿只存在于内存中，这里无需任何磁盘回滚。
        """
        self._draft_profile_name = None
        super().reject()
