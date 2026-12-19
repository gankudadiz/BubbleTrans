#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BubbleTrans - 文件浏览器组件

打开文件夹/压缩包、构建文件列表、搜索过滤、最近打开菜单。
"""

import os
import logging
from collections import Counter

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
    QToolButton, QMenu, QFileDialog, QMessageBox, QSizePolicy,
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QAction, QShortcut, QKeySequence

from utils.config import load_config, save_config, add_recent_folder, save_last_position, get_last_position
import utils.archive as archive

_logger = logging.getLogger("BubbleTrans")


class FileBrowser(QWidget):
    """文件浏览器：打开文件夹/压缩包 + 文件列表 + 搜索过滤 + 最近菜单"""

    source_changed = pyqtSignal(str)    # 来源路径变化（切换文件夹/压缩包时）
    file_selected = pyqtSignal(str)     # 用户点击文件 → 文件完整路径
    file_list_loaded = pyqtSignal()     # 文件列表构建完成

    IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp', '.bmp')

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source_path = ""           # 原始来源（目录或压缩包）
        self._current_folder = ""        # 实际图片目录
        self._archive_temp_dir = ""      # 压缩包解压缓存目录（项目 cache/ 下）
        self._last_open_error = None     # 最近一次打开失败：(title, message, critical)

        self._build_ui()

    def _build_ui(self):
        """搭建工具栏 + 搜索框 + 文件列表"""
        # 水平方向不主动抢宽度，避免长文件名把左侧侧边栏撑得很宽
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # --- 工具栏按钮：打开文件夹 / 打开压缩包 / 历史记录 ---
        self._open_btn = QToolButton()
        self._open_btn.setText("Open Folder")
        self._open_btn.setToolTip("打开文件夹")
        self._open_btn.clicked.connect(self._open_folder)

        self._archive_btn = QToolButton()
        self._archive_btn.setText("Open Archive")
        self._archive_btn.setToolTip("打开压缩包 (.cbz / .zip / .cbr)")
        self._archive_btn.clicked.connect(self._open_archive)

        self._history_btn = QToolButton()
        self._history_btn.setText("History")
        self._history_btn.setToolTip("最近 / 点击下拉查看最近打开")
        self._history_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        self._history_menu = QMenu(self)
        self._history_btn.setMenu(self._history_menu)
        self._refresh_history_menu()
        self._history_menu.aboutToShow.connect(self._refresh_history_menu)

        # 为左侧面板留出一些内边距，使 focus/hover 边框不会溢出到主图像区域。
        toolbar_layout = QVBoxLayout()
        toolbar_layout.setContentsMargins(6, 6, 6, 6)
        toolbar_layout.setSpacing(0)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_row.setContentsMargins(0, 0, 0, 0)

        btn_style = """
            QToolButton {
                min-height: 28px;
                padding: 4px 8px;
                border: 1px solid #555555;
                border-radius: 4px;
                background: #333333;
                color: #eeeeee;
            }
            QToolButton:hover {
                background: #3d3d3d;
                border: 1px solid #00bfa5;
            }
            QToolButton:pressed {
                background: #2a2a2a;
            }
            QToolButton:focus {
                outline: none;
                border: 1px solid #00bfa5;
            }
            QToolButton::menu-indicator {
                subcontrol-position: right center;
                subcontrol-origin: padding;
                right: 4px;
                width: 10px;
                height: 10px;
            }
        """
        for btn in (self._open_btn, self._archive_btn, self._history_btn):
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setMinimumHeight(28)
            btn.setStyleSheet(btn_style)
            btn_row.addWidget(btn)

        toolbar_layout.addLayout(btn_row)
        layout.addLayout(toolbar_layout)

        # --- 搜索框 ---
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("🔍 搜索文件名…")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(self._filter)
        layout.addWidget(self.search_box)

        # --- 文件列表 ---
        self.file_list = QListWidget()
        # 长文件名中间省略，不因内容把面板撑宽
        self.file_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.file_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.file_list.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.file_list.itemClicked.connect(self._on_file_clicked)
        layout.addWidget(self.file_list)

        # --- 快捷键 ---
        QShortcut(QKeySequence("Ctrl+F"), self, self._focus_search)
        QShortcut(QKeySequence("Escape"), self.search_box, self._clear_search)

    # ===================== 公开接口 =====================

    @property
    def current_folder(self):
        return self._current_folder

    @property
    def current_source_path(self):
        return self._source_path

    @property
    def current_file_index(self):
        return self.file_list.currentRow()

    def files_count(self):
        return self.file_list.count()

    def file_path_at(self, row):
        """按列表行号返回完整图片路径，无该项返回 None。

        列表项的显示文本可能是 basename，真实相对路径保存在 UserRole 中。
        """
        item = self.file_list.item(row)
        if not item:
            return None
        rel_path = item.data(Qt.ItemDataRole.UserRole) or item.text()
        return os.path.join(self._current_folder, rel_path.replace('/', os.sep))

    def current_file_path(self):
        """当前选中文件的完整路径，无选中返回 None"""
        return self.file_path_at(self.file_list.currentRow())

    def get_file_paths(self):
        """所有图片文件的完整路径列表（保持文件列表顺序）"""
        paths = []
        for i in range(self.file_list.count()):
            path = self.file_path_at(i)
            if path:
                paths.append(path)
        return paths

    def navigate(self, delta):
        """
        翻页。跳过隐藏项（搜索过滤结果）。到达边界时返回 None。
        """
        count = self.file_list.count()
        if count == 0:
            return None
        current = self.file_list.currentRow()
        new_row = current
        while True:
            new_row += delta
            if new_row < 0 or new_row >= count:
                return None
            if not self.file_list.item(new_row).isHidden():
                break
        self.file_list.setCurrentRow(new_row)
        return self.current_file_path()

    def restore_last(self):
        """自动恢复上次会话：静默尝试最近列表，跳过无法打开的路径。

        启动阶段不连续弹窗：只有在所有候选都失败时，才弹出最后一次失败原因。
        """
        cfg = load_config()
        recent = cfg.get("recent_folders", [])
        if not recent:
            return

        changed = False
        last_error = None
        for path in recent[:]:
            if not os.path.exists(path):
                recent.remove(path)
                changed = True
                continue

            if self._load_source(path, notify=False):
                if changed:
                    save_config({"recent_folders": recent})
                return

            last_error = self._last_open_error
            recent.remove(path)
            changed = True

        if changed:
            save_config({"recent_folders": recent})

        if last_error:
            title, message, critical = last_error
            if critical:
                QMessageBox.critical(self, title, message)
            else:
                QMessageBox.warning(self, title, message)

    def shutdown(self):
        """关闭时保存阅读位置（解压目录保留以便下次复用，不主动清理）"""
        if self._source_path and self.current_file_index >= 0:
            save_last_position(self._source_path, self.current_file_index)
        # 不再调用 _cleanup_archive_temp()：
        # cache/arc_<hash>/ 跨会话保留，供二次打开同一压缩包时复用

    # ===================== 内部：打开来源 =====================

    def _open_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Select Comic Folder")
        if path:
            self._load_source(path)

    def _open_archive(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Comic Archive",
            "",
            "Comic Archive (*.cbz *.zip *.cbr);;All Files (*.*)"
        )
        if path:
            self._load_source(path)

    def _load_source(self, path, notify=True):
        """统一加载入口：先校验/解压，全部成功后才提交新来源状态。

        返回 True 表示已切换来源；False 表示打开失败（当前来源保持不变）。
        notify=False 时不弹窗，失败信息记录在 _last_open_error 中，供启动恢复汇总提示。
        """
        self._last_open_error = None
        path = os.path.abspath(path)

        if os.path.isdir(path):
            _logger.info(f"_load_source: 打开目录 {path}")
            try:
                files = self._scan_image_files(path, recursive=False)
            except OSError as e:
                _logger.error(f"_load_source: 读取目录失败 {path}: {e}")
                return self._fail_open("错误", f"无法读取目录: {e}", notify, critical=True)

            if not files:
                return self._fail_open(
                    "未找到图片",
                    "该文件夹中没有可识别的图片（支持 JPG / PNG / WebP / BMP）。",
                    notify,
                )

            new_source = path
            new_folder = path
            new_archive_temp = ""

        elif os.path.isfile(path):
            ext = os.path.splitext(path)[1].lower()
            if ext not in archive.ARCHIVE_EXTS:
                return self._fail_open(
                    "不支持的格式",
                    f"不支持的文件格式：{ext or '(无后缀)'}\n\n"
                    f"当前仅支持 {archive.SUPPORTED_ARCHIVE_LABEL} 漫画压缩包，或打开图片文件夹。",
                    notify,
                )

            archive_name = os.path.basename(path)
            _logger.info(f"_load_source: 打开压缩包 {archive_name}")
            ok, error = archive.validate_archive(path)
            if not ok:
                _logger.warning(f"_load_source: 压缩包校验失败 {archive_name}: {error}")
                return self._fail_open("无法打开压缩包", error, notify)

            try:
                temp_dir, _image_files = archive.extract_to_temp(path)
                files = self._scan_image_files(temp_dir, recursive=True)
            except Exception as e:
                _logger.error(f"_load_source: 解压失败 {archive_name}: {e}")
                return self._fail_open(
                    "无法打开压缩包",
                    f"无法打开压缩包：{archive_name}\n\n{e}",
                    notify,
                    critical=True,
                )

            if not files:
                return self._fail_open(
                    "未找到图片",
                    "压缩包中没有可识别的图片（支持 JPG / PNG / WebP / BMP）。",
                    notify,
                )

            _logger.info(f"_load_source: 解压完成 {archive_name}（{len(files)} 张）")
            new_source = path
            new_folder = temp_dir
            new_archive_temp = temp_dir

        else:
            return self._fail_open(
                "路径无效",
                f"路径不存在或无法访问:\n{path}",
                notify,
            )

        # 只有确认新来源可用后，才保存旧来源阅读位置并提交状态
        if self._source_path and self.current_file_index >= 0:
            save_last_position(self._source_path, self.current_file_index)

        self._source_path = new_source
        self._current_folder = new_folder
        self._archive_temp_dir = new_archive_temp

        if new_archive_temp:
            # 解压完成后收敛缓存配额（保留最近 3 本，淘汰超出部分与孤儿缓存）
            archive.prune_archive_caches(active_source_path=new_source)
        else:
            # 打开普通目录时，也对压缩包缓存进行一次收敛维护
            archive.prune_archive_caches(active_source_path=None)

        # 先通知外部清理缓存（避免旧缓存污染新来源）
        self.source_changed.emit(new_source)
        # 再构建文件列表并触发首次加载
        self._build_file_list(files)
        add_recent_folder(new_source)
        return True

    def _fail_open(self, title, message, notify=True, critical=False):
        """记录打开失败；notify=True 时立即弹窗。始终返回 False。"""
        self._last_open_error = (title, message, critical)
        _logger.warning(f"打开失败: {title}: {message}")
        if notify:
            if critical:
                QMessageBox.critical(self, title, message)
            else:
                QMessageBox.warning(self, title, message)
        return False

    def _scan_image_files(self, folder, recursive=False):
        """扫描图片文件，返回相对 folder 的路径列表（统一使用 / 分隔）。"""
        if recursive:
            found = []
            for root, dirs, names in os.walk(folder):
                dirs[:] = [d for d in dirs if d != '__MACOSX']
                for name in names:
                    if name.startswith('.DS_Store'):
                        continue
                    if not name.lower().endswith(self.IMAGE_EXTENSIONS):
                        continue
                    full_path = os.path.join(root, name)
                    if not os.path.isfile(full_path):
                        continue
                    rel = os.path.relpath(full_path, folder).replace(os.sep, '/')
                    found.append(rel)
            found.sort()
            return found

        files = [
            f for f in os.listdir(folder)
            if not f.startswith('.DS_Store')
            and f.lower().endswith(self.IMAGE_EXTENSIONS)
            and os.path.isfile(os.path.join(folder, f))
        ]
        files.sort()
        return files

    def _build_file_list(self, files=None):
        """构建文件列表并恢复上次阅读位置。files 为相对路径列表。"""
        self.file_list.clear()

        if files is None:
            try:
                files = self._scan_image_files(
                    self._current_folder,
                    recursive=bool(self._archive_temp_dir),
                )
            except OSError as e:
                _logger.error(f"_build_file_list 失败: {e}")
                QMessageBox.critical(self, "错误", f"无法读取目录: {e}")
                return

        if not files:
            self.file_list_loaded.emit()
            return

        name_counts = Counter(os.path.basename(f).lower() for f in files)
        for rel_path in files:
            base_name = os.path.basename(rel_path)
            display = rel_path if name_counts[base_name.lower()] > 1 else base_name
            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, rel_path)
            item.setToolTip(rel_path)
            self.file_list.addItem(item)

        # 恢复上次位置
        last_idx = get_last_position(self._source_path)
        if 0 <= last_idx < len(files):
            self.file_list.setCurrentRow(last_idx)
        else:
            self.file_list.setCurrentRow(0)

        self.file_list_loaded.emit()

    # ===================== 内部：搜索过滤 =====================

    def _filter(self, query):
        q = query.strip().lower()
        for i in range(self.file_list.count()):
            item = self.file_list.item(i)
            item.setHidden(q not in item.text().lower() if q else False)

    def _focus_search(self):
        self.search_box.setFocus()
        self.search_box.selectAll()

    def _clear_search(self):
        self.search_box.clear()
        self.file_list.setFocus()

    # ===================== 内部：文件点击 =====================

    def _on_file_clicked(self, item):
        path = self.file_path_at(self.file_list.row(item))
        if path:
            self.file_selected.emit(path)

    # ===================== 内部：历史菜单 =====================

    def _refresh_history_menu(self):
        """刷新 History 按钮下拉菜单：最近记录 + 清除历史"""
        self._history_menu.clear()

        cfg = load_config()
        recent = cfg.get("recent_folders", [])
        if not recent:
            empty_action = self._history_menu.addAction("（无最近记录）")
            empty_action.setEnabled(False)
        else:
            for p in recent:
                display = self._truncate_path(p)
                action = self._history_menu.addAction(display)
                action.setToolTip(p)
                # pylint: disable=cell-var-from-loop
                action.triggered.connect(lambda checked, path=p: self._open_recent(path))

        self._history_menu.addSeparator()
        clear_action = self._history_menu.addAction("清除历史")
        clear_action.triggered.connect(self._clear_recent)

    @staticmethod
    def _truncate_path(path, max_len=60):
        if len(path) <= max_len:
            return path
        half = (max_len - 3) // 2
        return path[:half] + "..." + path[-half:]

    def _open_recent(self, path):
        if not os.path.exists(path):
            QMessageBox.warning(self, "路径无效", f"路径不存在:\n{path}")
            cfg = load_config()
            recent = cfg.get("recent_folders", [])
            if path in recent:
                recent.remove(path)
                save_config({"recent_folders": recent})
                self._refresh_history_menu()
            return
        self._load_source(path)

    def _clear_recent(self):
        save_config({"recent_folders": []})
        self._refresh_history_menu()

    # ===================== 内部：清理 =====================

    def _cleanup_archive_temp(self):
        """清理过期的解压缓存目录（委托给 LRU 配额与孤儿清理机制）"""
        try:
            archive.prune_archive_caches(active_source_path=self._source_path)
        except Exception as e:
            _logger.warning(f"_cleanup_archive_temp 收敛缓存异常: {e}")
