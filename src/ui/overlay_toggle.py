#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BubbleTrans - 图上译文开关按钮

一个带滑动开关的轻量按钮：左侧文字，右侧开关。
比直接高亮工具栏文字更直观，也避免文字本身被选中态染色。
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, QSize, QRect, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import QWidget


class OverlayToggleButton(QWidget):
    """文字 + 右侧滑动开关的组合按钮。"""

    toggled = pyqtSignal(bool)

    def __init__(self, text: str = "图上译文", checked: bool = True, parent=None):
        super().__init__(parent)
        self._text = text
        self._checked = bool(checked)
        self._hover = False
        self._pressed = False

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFixedHeight(30)

    # ===================== 状态 =====================

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        """程序设置状态，不触发 toggled 信号。"""
        checked = bool(checked)
        if checked != self._checked:
            self._checked = checked
            self.update()

    def toggle(self) -> None:
        self._checked = not self._checked
        self.update()
        self.toggled.emit(self._checked)

    # ===================== 尺寸 =====================

    def _text_font(self) -> QFont:
        font = QFont(self.font())
        font.setPointSize(10)
        return font

    def sizeHint(self) -> QSize:
        # 用实际绘制字体的宽度估算，避免不同 DPI 下截断。
        width = QFontMetrics(self._text_font()).horizontalAdvance(self._text)
        return QSize(width + 10 + 10 + 32 + 10, 30)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    # ===================== 绘制 =====================

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect().adjusted(1, 1, -1, -1)
        if self._checked:
            bg = QColor("#2f4a3b")
            hover_bg = QColor("#365542")
            border = QColor("#4caf50")
        else:
            bg = QColor("#333333")
            hover_bg = QColor("#3d3d3d")
            border = QColor("#5a5a5a")

        if self._hover:
            bg = hover_bg
        if self._pressed:
            bg = bg.darker(115)

        painter.setPen(QPen(border, 1))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 6, 6)

        # 文字
        font = self._text_font()
        painter.setFont(font)
        painter.setPen(QColor("#f2f2f2"))
        text_rect = rect.adjusted(10, 0, -50, 0)
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._text,
        )

        # 右侧滑动开关
        track_w, track_h = 32, 18
        track_x = rect.right() - 10 - track_w + 1
        track_y = rect.top() + (rect.height() - track_h) // 2
        track_rect = QRect(track_x, track_y, track_w, track_h)
        track_color = QColor("#4caf50") if self._checked else QColor("#5a5a5a")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track_rect, track_h // 2, track_h // 2)

        knob_d = 14
        knob_y = track_y + (track_h - knob_d) // 2
        knob_x = track_x + (track_w - knob_d - 2) if self._checked else track_x + 2
        painter.setBrush(QColor("#ffffff"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(knob_x, knob_y, knob_d, knob_d)

    # ===================== 鼠标 / 键盘 =====================

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.rect().contains(event.position().toPoint()):
                self.toggle()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.toggle()
            event.accept()
            return
        super().keyPressEvent(event)
