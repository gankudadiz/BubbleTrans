#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""屏幕方向与窗口状态的纯判断函数，便于单独测试。"""

from __future__ import annotations

from PyQt6.QtCore import Qt


def screen_is_portrait(screen) -> bool:
    """判断 QScreen（或测试用的假对象）是否为竖屏。

    Qt 在部分虚拟/远程显示环境只返回 PrimaryOrientation，此时退回比较
    geometry 的宽高；真实旋转屏幕时 QScreen.orientation 会给出 Portrait。
    """
    if screen is None:
        return False

    try:
        orientation = screen.orientation()
    except Exception:
        orientation = None

    name = getattr(orientation, "name", "")
    if "Portrait" in name:
        return True
    if "Landscape" in name:
        return False

    try:
        geometry = screen.geometry()
        return geometry.height() > geometry.width()
    except Exception:
        return False


def window_state_is_reader_maximized(state) -> bool:
    """标准最大化窗口或全屏窗口才算阅读形态；普通窗口不切换。"""
    try:
        maximized = bool(state & Qt.WindowState.WindowMaximized)
        fullscreen = bool(state & Qt.WindowState.WindowFullScreen)
        return maximized or fullscreen
    except (TypeError, AttributeError):
        return False


def should_use_portrait_mode(screen, window_state) -> bool:
    """只有当前屏幕为竖屏且窗口处于最大化/全屏时才使用竖屏布局。"""
    return screen_is_portrait(screen) and window_state_is_reader_maximized(window_state)
