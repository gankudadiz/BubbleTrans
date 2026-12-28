#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""竖屏模式的右侧边缘页码小浮窗。

只显示当前页和上下相邻页码。拖动/滚轮/方向键改变的是预览数字，
松手或确认后才发出 page_committed，避免快速转过很多页时频繁加载图片。
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, QRectF, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QFrame, QLabel, QVBoxLayout


class PageWheelPopup(QFrame):
    page_committed = pyqtSignal(int)  # 0-based 页码
    closed = pyqtSignal()

    LABEL_SIZE = 44
    LABEL_COUNT = 5
    STEP_PX = 34.0
    COMMIT_DELAY_MS = 280

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("pageWheelPopup")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(64, 244)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(2)

        self._labels = []
        for _ in range(self.LABEL_COUNT):
            label = QLabel(self)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setFixedSize(self.LABEL_SIZE, self.LABEL_SIZE)
            layout.addWidget(label, 0, Qt.AlignmentFlag.AlignHCenter)
            self._labels.append(label)

        self._total = 0
        self._start_index = 0
        self._preview_index = 0
        self._drag_start_y = 0.0
        self._drag_start_index = 0
        self._dragging = False
        self._closing = False

        self._commit_timer = QTimer(self)
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(self.COMMIT_DELAY_MS)
        self._commit_timer.timeout.connect(self._commit_if_changed)

        self._render_labels()
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setBrush(QColor(12, 20, 21, 238))
        painter.setPen(QPen(QColor("#3d5c5f"), 1))
        radius = self.width() / 2
        painter.drawRoundedRect(rect, radius, radius)

    # ===================== 状态 =====================

    @property
    def preview_index(self) -> int:
        return self._preview_index

    def open_at(self, index: int, total: int) -> None:
        """显示浮窗并把当前页设为预览起点。"""
        if total <= 0:
            return
        self._total = int(total)
        self._start_index = max(0, min(int(index), self._total - 1))
        self._preview_index = self._start_index
        self._dragging = False
        self._commit_timer.stop()
        self._render_labels()
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.PopupFocusReason)

    def close_popup(self) -> None:
        """不提交预览页码，直接关闭。"""
        if self._closing:
            return
        self._closing = True
        self._commit_timer.stop()
        self._dragging = False
        was_visible = self.isVisible()
        self.hide()
        self._closing = False
        if was_visible:
            self.closed.emit()

    def _clamp_preview(self, index: int) -> int:
        return max(0, min(index, self._total - 1))

    def _set_preview(self, index: int) -> None:
        if self._total <= 0:
            return
        new_index = self._clamp_preview(index)
        if new_index == self._preview_index:
            return
        self._preview_index = new_index
        self._render_labels()

    def _render_labels(self) -> None:
        center = self.LABEL_COUNT // 2
        for position, label in enumerate(self._labels):
            page_index = self._preview_index + (position - center)
            if self._total > 0 and 0 <= page_index < self._total:
                label.setText(str(page_index + 1))
            else:
                label.setText("")

            if position == center:
                label.setStyleSheet(
                    "background-color: #2dd4bf; color: #06231e;"
                    " border-radius: 22px; font-size: 24px; font-weight: 800;"
                )
            else:
                distance = abs(position - center)
                alpha = 205 if distance == 1 else 135
                label.setStyleSheet(
                    "background-color: transparent;"
                    f" color: rgba(120, 144, 138, {alpha});"
                    " font-size: 14px;"
                )

    # ===================== 提交 =====================

    def _commit(self) -> None:
        if self._total <= 0:
            return
        self._commit_timer.stop()
        index = self._preview_index
        self.hide()
        self.page_committed.emit(index)

    def _commit_if_changed(self) -> None:
        if self._preview_index != self._start_index:
            self._commit()

    # ===================== 鼠标 / 滚轮 / 键盘 =====================

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_start_y = event.position().y()
            self._drag_start_index = self._preview_index
            self._commit_timer.stop()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            delta = self._drag_start_y - event.position().y()
            steps = round(delta / self.STEP_PX)
            self._set_preview(self._drag_start_index + steps)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            if self._preview_index != self._start_index:
                self._commit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self._total <= 0:
            return
        if event.angleDelta().y() == 0:
            return
        # 向上滚回到更小的页码，向下滚去更大的页码。
        step = -1 if event.angleDelta().y() > 0 else 1
        self._set_preview(self._preview_index + step)
        self._commit_timer.start()
        event.accept()

    def keyPressEvent(self, event):
        if self._total <= 0:
            return
        if event.key() == Qt.Key.Key_Up:
            self._set_preview(self._preview_index - 1)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Down:
            self._set_preview(self._preview_index + 1)
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._commit()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.close_popup()
            event.accept()
            return
        super().keyPressEvent(event)
