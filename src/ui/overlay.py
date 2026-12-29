#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BubbleTrans - 图上译文绘制

把 LLM 返回的译文和归一化 bbox 画成一张透明 overlay 图层。
不修改原图，不跑 inpainting，也不依赖 GPU。
"""

from __future__ import annotations

import os
import statistics
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont


DEFAULT_FONT_PX = 40
DEFAULT_FONT_REFERENCE_HEIGHT = 3057
DEFAULT_MIN_FONT_PX = 10


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_root = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or ""
    font_dir = Path(font_root) / "Fonts"
    for name in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "arial.ttf"):
        path = font_dir / name
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return ImageFont.load_default()


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    if not text:
        return []
    lines: list[str] = []
    current = ""
    for ch in text.replace("\r", "").replace("\n", " "):
        trial = current + ch
        if draw.textlength(trial, font=font) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = ch
    if current:
        lines.append(current)
    return lines


def fit_font_size(
    draw: ImageDraw.ImageDraw,
    text: str,
    box: tuple[int, int, int, int],
    pad: int,
    max_font: int,
    min_font: int,
) -> int:
    x1, y1, x2, y2 = box
    bw, bh = max(1, x2 - x1), max(1, y2 - y1)
    for font_size in range(max_font, min_font - 1, -1):
        font = load_font(font_size)
        lines = wrap_text(draw, text, font, max(10, bw - 2 * pad))
        line_h = font_size + 3
        total_h = len(lines) * line_h
        if total_h <= bh - 2 * pad and all(
            draw.textlength(line, font=font) <= bw - 2 * pad for line in lines
        ):
            return font_size
    return min_font


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _bbox_to_pixels(bbox: Any, page_w: int, page_h: int) -> tuple[int, int, int, int] | None:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        x1, y1, x2, y2 = [float(v) for v in bbox]
    except (TypeError, ValueError):
        return None
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    # The prompt asks for 0..1000. Be forgiving if a model returns 0..1.
    if max(abs(x1), abs(y1), abs(x2), abs(y2)) <= 1.5:
        x1, y1, x2, y2 = x1 * 1000, y1 * 1000, x2 * 1000, y2 * 1000
    x1 = max(0, min(1000, x1))
    y1 = max(0, min(1000, y1))
    x2 = max(0, min(1000, x2))
    y2 = max(0, min(1000, y2))
    return (
        round(x1 / 1000 * page_w),
        round(y1 / 1000 * page_h),
        round(x2 / 1000 * page_w),
        round(y2 / 1000 * page_h),
    )


def render_overlay(
    page_w: int,
    page_h: int,
    blocks: list[dict[str, Any]],
    settings: dict[str, Any] | None = None,
) -> Image.Image:
    """Return a transparent RGBA overlay with translated text cards."""
    settings = settings or {}
    font_px = _safe_int(settings.get("font_px"), DEFAULT_FONT_PX)
    reference_height = max(1, _safe_int(settings.get("font_reference_height"), DEFAULT_FONT_REFERENCE_HEIGHT))
    min_font = max(6, _safe_int(settings.get("min_font_px"), DEFAULT_MIN_FONT_PX))
    card_size = settings.get("card_size", "text")
    font_reference = settings.get("font_reference", "height")

    ratio = font_px / reference_height
    if font_reference == "short-side":
        reference = min(page_w, page_h)
    else:
        # Height keeps portrait/landscape pages of the same height consistent;
        # the width cap prevents tall webtoon strips from getting huge text.
        reference = min(page_h, page_w * 1.6)
    global_max_font = max(min_font, int(reference * ratio))

    overlay = Image.new("RGBA", (page_w, page_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    margin = max(4, min(page_w, page_h) // 300)
    pad = max(4, min(page_w, page_h) // 400)

    items: list[dict[str, Any]] = []
    for block in blocks:
        text = str(block.get("translation") or block.get("original") or "").strip()
        if not text:
            continue
        # Only short sound effects are skipped. Long narration is sometimes
        # misclassified as "sfx" by the model; do not hide it just for that.
        if str(block.get("type", "")).lower() == "sfx" and len(text) <= 8:
            continue
        box = _bbox_to_pixels(block.get("bbox"), page_w, page_h)
        if box is None:
            continue
        x1 = max(0, box[0] - margin)
        y1 = max(0, box[1] - margin)
        x2 = min(page_w, box[2] + margin)
        y2 = min(page_h, box[3] + margin)
        if x2 - x1 < 8 or y2 - y1 < 8:
            continue
        fit = fit_font_size(draw, text, (x1, y1, x2, y2), pad, global_max_font, min_font)
        items.append({"text": text, "box": (x1, y1, x2, y2), "fit": fit})

    if not items:
        return overlay

    base_font = global_max_font
    if settings.get("page_font", True):
        base_font = max(min_font, int(statistics.median(item["fit"] for item in items)))

    for item in items:
        x1, y1, x2, y2 = item["box"]
        text = item["text"]
        font_size = min(base_font, item["fit"])
        font = load_font(font_size)
        bw, bh = max(1, x2 - x1), max(1, y2 - y1)
        lines = wrap_text(draw, text, font, max(10, bw - 2 * pad))
        line_h = font_size + 3
        total_h = len(lines) * line_h

        # Long text: first shrink; only then allow a limited rightward /
        # downward overflow. Never move the card up or let it run down the page.
        if total_h > bh - 2 * pad:
            max_extra_w = max(8, int(bw * 0.15))
            x2_try = min(page_w, x2 + max_extra_w)
            bw_try = max(1, x2_try - x1)
            lines_try = wrap_text(draw, text, font, max(10, bw_try - 2 * pad))
            total_h_try = len(lines_try) * line_h
            if total_h_try <= bh - 2 * pad:
                x2, bw, lines, total_h = x2_try, bw_try, lines_try, total_h_try
            else:
                max_extra_h = max(8, int(bh * 0.15))
                y2_try = min(page_h, y2 + max_extra_h)
                if total_h <= (y2_try - y1) - 2 * pad:
                    y2 = y2_try
                    bh = max(1, y2 - y1)

        # Last resort for very long text: shrink further before growing.
        # The normal path above already limits overflow to ~15%.
        if total_h > bh - 2 * pad:
            fallback_size = max(6, min_font - 4)
            if fallback_size < font_size:
                font_size = fallback_size
                font = load_font(font_size)
                lines = wrap_text(draw, text, font, max(10, bw - 2 * pad))
                line_h = font_size + 3
                total_h = len(lines) * line_h
                if total_h > bh - 2 * pad:
                    y2 = min(page_h, max(y2, y1 + total_h + 2 * pad))
                    bh = max(1, y2 - y1)

        if card_size == "text":
            text_w = max((draw.textlength(line, font=font) for line in lines), default=0)
            card_w = min(bw, max(1, int(text_w) + 2 * pad))
            card_h = min(bh, max(1, total_h + 2 * pad))
            # Keep the balanced, centered placement from the earlier version.
            cx = (x1 + x2) / 2
            cy = (y1 + y2) / 2
            cx1 = max(0, min(page_w - card_w, round(cx - card_w / 2)))
            cy1 = max(0, min(page_h - card_h, round(cy - card_h / 2)))
            x1, y1, x2, y2 = cx1, cy1, cx1 + card_w, cy1 + card_h
            bw, bh = card_w, card_h
        draw.rounded_rectangle(
            [x1, y1, x2, y2],
            radius=max(6, min(bw, bh) // 12),
            fill=(255, 255, 255, 238),
            outline=(0, 0, 0, 180),
            width=2,
        )
        y = y1 + max(pad, (bh - total_h) // 2)
        for line in lines:
            draw.text((x1 + pad, y), line, fill=(0, 0, 0, 255), font=font)
            y += line_h
    return overlay
