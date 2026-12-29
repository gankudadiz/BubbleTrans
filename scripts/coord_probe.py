#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Coordinate probe for BubbleTrans.

This is a small experiment harness: send one comic page (or a crop) to the
currently configured vision model, ask for text blocks with normalized
bounding boxes, map them back to the page, and draw debug overlays.

It intentionally does NOT modify the application's translation pipeline.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

try:
    from openai import OpenAI
except ImportError as exc:  # pragma: no cover - dependency is already in the app
    raise SystemExit("openai package is required (use .venv\\Scripts\\python.exe)") from exc


ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"

# Windows consoles may default to GBK; the model can return bullets/arrows.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


@dataclass
class Profile:
    name: str
    api_key: str
    base_url: str
    model: str
    protocol: str
    disable_thinking: bool


def load_profile(name: str | None) -> Profile:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    active = name or config.get("active_profile", "默认")
    profiles = config.get("profiles", {})
    if active not in profiles:
        raise SystemExit(f"Unknown profile {active!r}; available: {', '.join(profiles)}")
    p = profiles[active]
    return Profile(
        name=active,
        api_key=p.get("api_key", ""),
        base_url=p.get("base_url", "").rstrip("/"),
        model=p.get("model", ""),
        protocol=(p.get("protocol") or "openai").lower(),
        disable_thinking=bool(p.get("disable_thinking", True)),
    )


def encode_image(img: Image.Image, quality: int = 92) -> str:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def add_grid(img: Image.Image) -> Image.Image:
    """Draw a faint 10x10 calibration grid with 0-1000 edge labels."""
    base = img.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = base.size
    line_color = (255, 255, 255, 120)
    edge_color = (255, 255, 0, 220)

    for i in range(1, 10):
        x = round(w * i / 10)
        y = round(h * i / 10)
        draw.line([(x, 0), (x, h)], fill=line_color, width=max(1, w // 1000))
        draw.line([(0, y), (w, y)], fill=line_color, width=max(1, h // 1000))

    # Border ticks / labels. Keep labels small so they do not hide dialogue.
    font_size = max(12, min(w, h) // 55)
    font_root = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or ""
    font_path = Path(font_root) / "Fonts" / "arial.ttf"
    try:
        font = ImageFont.truetype(str(font_path), font_size)
    except OSError:
        font = ImageFont.load_default()
    for i in range(0, 11):
        x = round(w * i / 10)
        y = round(h * i / 10)
        label = str(i * 100)
        if i < 10:
            draw.text((min(x + 3, w - 40), 2), label, fill=edge_color, font=font)
            draw.text((2, min(y + 3, h - font_size - 2)), label, fill=edge_color, font=font)

    return Image.alpha_composite(base, overlay).convert("RGB")


def build_prompt(width: int, height: int, is_crop: bool, grid: bool, bubble_bbox: bool = False) -> str:
    crop_note = "This image is a crop of a larger comic page; coordinates are relative to this crop." if is_crop else "This image is a complete comic page."
    grid_note = "A faint 10x10 coordinate grid is overlaid. Use it to anchor your coordinates." if grid else ""
    bubble_field = ',\n      "bubble_bbox": [x1, y1, x2, y2]' if bubble_bbox else ""
    bubble_note = (
        "- For speech bubbles, narration boxes, and captions, also return bubble_bbox: the box covering the whole bubble/box, not just the letters.\n"
        "- For free-floating text (SFX, titles, signs), bubble_bbox may be the same as bbox or omitted.\n"
        if bubble_bbox
        else ""
    )
    return f"""You are a precise comic-page text-grounding assistant.
{crop_note}
The image is {width}x{height} pixels; its aspect ratio may be portrait, landscape, square, or unusual. Do not assume 3:4.
{grid_note}

Return ONLY valid JSON, no markdown fences, no commentary. Schema:
{{
  "blocks": [
    {{
      "id": 1,
      "type": "dialogue|narration|sfx|other",
      "original": "original text, best effort",
      "translation": "natural Simplified Chinese translation",
      "reading_order": 1,
      "bbox": [x1, y1, x2, y2]{bubble_field}
    }}
  ]
}}

Coordinate rules:
- x1,y1,x2,y2 are integers in 0..1000, relative to the ENTIRE image.
- (0,0) is the top-left of this image; (1000,1000) is the bottom-right.
- Use ONE page-level coordinate system. Do NOT use panel-local coordinates.
- Do NOT reset coordinates at panel borders, gutters, or the spine.
- If a text block is vertical or tilted, return an axis-aligned box that covers it.
- Include every readable text block. Do not merge separate speech bubbles.
- Do not include text that is not part of the comic (e.g., UI, watermarks).
- If there is no text, return {{"blocks": []}}.
{bubble_note}"""


def extract_json(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    # Strip markdown fences if present.
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # Fallback: first object-looking substring.
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start : end + 1])
    raise ValueError("model did not return a JSON object")


def normalize_bbox(raw: Any, sent_size: tuple[int, int]) -> tuple[list[int], str]:
    """Return bbox in 0..1000 and a note about the source convention."""
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise ValueError(f"bad bbox: {raw!r}")
    vals = [float(v) for v in raw]
    x1, y1, x2, y2 = vals
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1

    mx = max(abs(x1), abs(y1), abs(x2), abs(y2))
    mode = "0..1000"
    if mx <= 1.5:
        # Model returned 0..1 floats.
        x1, y1, x2, y2 = x1 * 1000, y1 * 1000, x2 * 1000, y2 * 1000
        mode = "0..1"
    elif mx > 1000.5:
        # Model returned pixel coordinates relative to the image it saw.
        w, h = sent_size
        x1, y1, x2, y2 = x1 / w * 1000, y1 / h * 1000, x2 / w * 1000, y2 / h * 1000
        mode = "pixels"
    return [max(0, min(1000, round(v))) for v in (x1, y1, x2, y2)], mode


def map_to_page(bbox: list[int], crop: tuple[int, int, int, int] | None) -> list[int]:
    x0, y0, x1, y1 = crop if crop else (0, 0, 0, 0)
    if not crop:
        raise ValueError("crop is required")
    cw, ch = x1 - x0, y1 - y0
    bx1, by1, bx2, by2 = bbox
    return [
        round(x0 + bx1 / 1000 * cw),
        round(y0 + by1 / 1000 * ch),
        round(x0 + bx2 / 1000 * cw),
        round(y0 + by2 / 1000 * ch),
    ]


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


def draw_bboxes(img: Image.Image, blocks: list[dict[str, Any]], page_boxes: list[list[int]]) -> Image.Image:
    out = img.convert("RGB").copy()
    draw = ImageDraw.Draw(out)
    font = load_font(max(16, min(out.size) // 45))
    for block, box in zip(blocks, page_boxes):
        x1, y1, x2, y2 = box
        draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=max(3, min(out.size) // 500))
        label = f"#{block.get('id', '?')}"
        draw.rectangle([x1, y1, x1 + 52, y1 + 30], fill=(255, 0, 0))
        draw.text((x1 + 5, y1 + 3), label, fill=(255, 255, 255), font=font)
    return out


def fit_font_size(
    draw: ImageDraw.ImageDraw,
    text: str,
    box: tuple[int, int, int, int],
    pad: int,
    max_font: int,
    min_font: int,
) -> int:
    """Largest font size (up to max_font) whose wrapped text fits the box."""
    x1, y1, x2, y2 = box
    bw, bh = max(1, x2 - x1), max(1, y2 - y1)
    for font_size in range(max_font, min_font - 1, -1):
        font = load_font(font_size)
        lines = wrap_text(draw, text, font, max(10, bw - 2 * pad))
        line_h = font_size + 3
        total_h = len(lines) * line_h
        if total_h <= bh - 2 * pad and all(draw.textlength(line, font=font) <= bw - 2 * pad for line in lines):
            return font_size
    return min_font


def draw_translation_overlay(
    img: Image.Image,
    blocks: list[dict[str, Any]],
    page_boxes: list[list[int]],
    include_sfx: bool = False,
    max_font_ratio: float = 0.015,
    min_font: int = 10,
    page_font: bool = True,
    card_size: str = "text",
    font_reference: str = "height",
) -> Image.Image:
    out = img.convert("RGBA")
    layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    page_w, page_h = out.size
    if font_reference == "short-side":
        reference = min(out.size)
    else:
        # Height is stable across portrait/landscape pages of the same height,
        # while the width cap keeps tall webtoon strips from getting huge text.
        reference = min(page_h, page_w * 1.5)
    global_max_font = max(min_font, int(reference * max_font_ratio))
    margin = max(4, min(out.size) // 300)
    pad = max(4, min(out.size) // 400)

    items: list[dict[str, Any]] = []
    for block, box in zip(blocks, page_boxes):
        if not include_sfx and str(block.get("type", "")).lower() == "sfx":
            continue
        text = str(block.get("translation") or block.get("original") or "").strip()
        if not text:
            continue
        x1 = max(0, box[0] - margin)
        y1 = max(0, box[1] - margin)
        x2 = min(page_w, box[2] + margin)
        y2 = min(page_h, box[3] + margin)
        if x2 - x1 < 8 or y2 - y1 < 8:
            continue
        fit = fit_font_size(draw, text, (x1, y1, x2, y2), pad, global_max_font, min_font)
        items.append(
            {
                "text": text,
                "box": (x1, y1, x2, y2),
                "fit": fit,
            }
        )

    if not items:
        return out.convert("RGB")

    # One page-level size for short dialogue; long text still shrinks below it.
    base_font = global_max_font
    if page_font:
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
        if total_h > bh - 2 * pad:
            # Last resort: grow downward only, so the card stays inside its column.
            y2 = min(page_h, max(y2, y1 + total_h + 2 * pad))
            bw, bh = max(1, x2 - x1), max(1, y2 - y1)
        if card_size == "text":
            # Make the card only as large as the translated text. This is the
            # main anti-overlap knob: it can leave original lettering visible,
            # but it stops long cards from swallowing neighbouring bubbles.
            text_w = max((draw.textlength(line, font=font) for line in lines), default=0)
            card_w = min(bw, max(1, int(text_w) + 2 * pad))
            card_h = min(bh, max(1, total_h + 2 * pad))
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
    return Image.alpha_composite(out, layer).convert("RGB")


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe VLM coordinate grounding on a comic page.")
    parser.add_argument("--image", required=True, help="Path to a comic page image")
    parser.add_argument("--profile", default=None, help="config.json profile name (default: active profile)")
    parser.add_argument("--crop", default=None, help="Optional crop in original pixels: x0,y0,x1,y1")
    parser.add_argument("--grid", action="store_true", help="Overlay a faint calibration grid on the sent image")
    parser.add_argument("--max-side", type=int, default=2400, help="Resize sent image so longest side <= this")
    parser.add_argument("--out-dir", default=str(ROOT / "cache" / "coord_probe"), help="Output directory")
    parser.add_argument("--no-translate", action="store_true", help="Ask for original text + boxes only")
    parser.add_argument("--include-sfx", action="store_true", help="Also overlay SFX translations")
    parser.add_argument("--bubble-bbox", action="store_true", help="Ask the model for a whole-bubble bbox in addition to the text bbox")
    parser.add_argument("--overlay-source", choices=["text", "bubble"], default="text", help="Use text bbox or bubble bbox for the overlay card")
    parser.add_argument("--max-font-ratio", type=float, default=0.015, help="Max font size as a fraction of the image's short side")
    parser.add_argument("--min-font", type=int, default=10, help="Minimum font size in pixels")
    parser.add_argument("--no-page-font", action="store_true", help="Use per-block max font instead of one page-level median size")
    parser.add_argument("--card-size", choices=["text", "bbox"], default="text", help="Shrink cards to the translated text, or keep the whole source bbox")
    parser.add_argument("--font-reference", choices=["height", "short-side"], default="height", help="Scale font from page height (stable across orientation) or the short side")
    args = parser.parse_args()

    profile = load_profile(args.profile)
    if not profile.api_key:
        raise SystemExit(f"Profile {profile.name!r} has no API key")

    src_path = Path(args.image)
    if not src_path.exists():
        raise SystemExit(f"Image not found: {src_path}")
    page = Image.open(src_path).convert("RGB")
    page_size = page.size

    crop: tuple[int, int, int, int] | None = None
    if args.crop:
        crop = tuple(int(v) for v in args.crop.split(","))
        if len(crop) != 4:
            raise SystemExit("--crop must be x0,y0,x1,y1")
        x0, y0, x1, y1 = crop
        if not (0 <= x0 < x1 <= page_size[0] and 0 <= y0 < y1 <= page_size[1]):
            raise SystemExit(f"Invalid crop {crop} for page {page_size}")
        source_for_model = page.crop(crop)
    else:
        crop = (0, 0, page_size[0], page_size[1])
        source_for_model = page

    # Preserve aspect ratio; never squash.
    sent = source_for_model.copy()
    if args.max_side > 0 and max(sent.size) > args.max_side:
        ratio = args.max_side / max(sent.size)
        sent = sent.resize((max(1, round(sent.width * ratio)), max(1, round(sent.height * ratio))), Image.Resampling.LANCZOS)
    sent_size = sent.size

    if args.grid:
        sent_for_model = add_grid(sent)
    else:
        sent_for_model = sent

    prompt = build_prompt(sent_size[0], sent_size[1], is_crop=bool(args.crop), grid=args.grid, bubble_bbox=args.bubble_bbox)
    if args.no_translate:
        prompt = prompt.replace('"translation": "natural Simplified Chinese translation",\n', "")

    print(f"profile={profile.name} model={profile.model} base_url={profile.base_url}")
    print(f"page={page_size} crop={crop} sent={sent_size} grid={args.grid}")
    print("calling model...")
    t0 = time.perf_counter()

    client = OpenAI(base_url=profile.base_url, api_key=profile.api_key)
    kwargs: dict[str, Any] = {
        "model": profile.model,
        "messages": [
            {"role": "system", "content": prompt},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encode_image(sent_for_model)}"}},
                    {"type": "text", "text": "Analyze this image and return the JSON now."},
                ],
            },
        ],
        "temperature": 0.1,
        "max_tokens": 4096,
    }
    if profile.disable_thinking:
        kwargs["extra_body"] = {"thinking": {"type": "disabled"}}

    try:
        response = client.chat.completions.create(**kwargs)
    except Exception as exc:
        print(f"API call failed: {exc}", file=sys.stderr)
        return 2

    elapsed = time.perf_counter() - t0
    content = response.choices[0].message.content or ""
    usage = getattr(response, "usage", None)
    print(f"elapsed={elapsed:.2f}s usage={getattr(usage, 'total_tokens', None)}")
    print("raw response:")
    print(content[:4000])

    try:
        data = extract_json(content)
    except Exception as exc:
        print(f"JSON parse failed: {exc}", file=sys.stderr)
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "raw_response.txt").write_text(content, encoding="utf-8")
        return 3

    raw_blocks = data.get("blocks", [])
    if not isinstance(raw_blocks, list):
        raw_blocks = []

    blocks: list[dict[str, Any]] = []
    page_boxes: list[list[int]] = []
    bubble_boxes: list[list[int]] = []
    overlay_boxes: list[list[int]] = []
    coordinate_modes: list[str] = []
    for idx, block in enumerate(raw_blocks, 1):
        if not isinstance(block, dict):
            continue
        try:
            norm_box, mode = normalize_bbox(block.get("bbox"), sent_size)
        except Exception as exc:
            print(f"skip block #{idx}: {exc}")
            continue
        page_box = map_to_page(norm_box, crop)
        coordinate_modes.append(mode)
        item = dict(block)
        item["id"] = block.get("id", idx)
        item["bbox_norm"] = norm_box
        item["bbox_page"] = page_box
        item["coordinate_mode"] = mode
        bubble_page = page_box
        if block.get("bubble_bbox"):
            try:
                bubble_norm, bubble_mode = normalize_bbox(block.get("bubble_bbox"), sent_size)
                bubble_page = map_to_page(bubble_norm, crop)
                item["bubble_bbox_norm"] = bubble_norm
                item["bubble_bbox_page"] = bubble_page
                item["bubble_coordinate_mode"] = bubble_mode
            except Exception as exc:
                print(f"ignore bad bubble_bbox #{idx}: {exc}")
        overlay_box = bubble_page if args.overlay_source == "bubble" else page_box
        blocks.append(item)
        page_boxes.append(page_box)
        bubble_boxes.append(bubble_page)
        overlay_boxes.append(overlay_box)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = src_path.stem
    suffix = f"_crop_{crop[0]}_{crop[1]}" if args.crop else ""
    suffix += f"_s{args.max_side}"
    suffix += "_grid" if args.grid else ""
    suffix += f"_ov{args.overlay_source}"
    suffix += f"_f{int(args.max_font_ratio * 1000)}"
    suffix += "_pfont" if not args.no_page_font else "_pblock"
    suffix += f"_cs{args.card_size}"
    suffix += f"_fr{args.font_reference}"
    base = out_dir / f"{stem}{suffix}"

    # Save sent image for inspection.
    sent_for_model.save(base.with_name(base.name + "_sent.jpg"), quality=92)
    # Save mapped bboxes and overlay on the ORIGINAL page.
    draw_bboxes(page, blocks, page_boxes).save(base.with_name(base.name + "_bboxes.jpg"), quality=92)
    if args.bubble_bbox:
        draw_bboxes(page, blocks, bubble_boxes).save(base.with_name(base.name + "_bubbleboxes.jpg"), quality=92)
    draw_translation_overlay(
        page,
        blocks,
        overlay_boxes,
        include_sfx=args.include_sfx,
        max_font_ratio=args.max_font_ratio,
        min_font=args.min_font,
        page_font=not args.no_page_font,
        card_size=args.card_size,
        font_reference=args.font_reference,
    ).save(base.with_name(base.name + "_overlay.jpg"), quality=92)

    meta = {
        "image": str(src_path),
        "profile": profile.name,
        "model": profile.model,
        "base_url": profile.base_url,
        "page_size": page_size,
        "crop": crop,
        "sent_size": sent_size,
        "grid": args.grid,
        "bubble_bbox": args.bubble_bbox,
        "overlay_source": args.overlay_source,
        "max_font_ratio": args.max_font_ratio,
        "min_font": args.min_font,
        "card_size": args.card_size,
        "font_reference": args.font_reference,
        "elapsed_seconds": round(elapsed, 2),
        "usage": {
            "prompt_tokens": getattr(usage, "prompt_tokens", None),
            "completion_tokens": getattr(usage, "completion_tokens", None),
            "total_tokens": getattr(usage, "total_tokens", None),
        },
        "coordinate_modes": sorted(set(coordinate_modes)),
        "blocks": blocks,
        "raw": data,
    }
    (base.with_name(base.name + "_meta.json")).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"blocks={len(blocks)} coordinate_modes={sorted(set(coordinate_modes))}")
    print(f"wrote {base.with_name(base.name + '_bboxes.jpg')}")
    print(f"wrote {base.with_name(base.name + '_overlay.jpg')}")
    print(f"wrote {base.with_name(base.name + '_meta.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
