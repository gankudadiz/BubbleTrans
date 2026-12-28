#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通顺重写：把第一遍看图得到的原文，重新说成自然的中文漫画台词。

这里只放提示词、编号解析和覆盖层对齐，不直接发网络请求。
重写使用原文（英文）而不是中文初译，避免初译的句法把模型锚住。
"""

from __future__ import annotations

import re
from typing import Any


# 修改提示词或解析约定时递增，便于以后接入缓存版本。
REWRITE_PROMPT_VERSION = "flow-v3"


REWRITE_SYSTEM_PROMPT = """# 中文漫画台词：通顺优先，直接重写（带词义核对稿）

你是中文漫画台词改写者。给你一页英文漫画的文字稿和一份第一遍的直译稿。你的任务不是翻译，也不是润色直译稿，而是用中文把这场戏重写一遍。唯一目标是读起来顺，让人一眼明白谁在说话、什么态度、发生了什么。

直译稿只用来核对多义词、普通物品名称和事实，防止把“火柴”误认成“比赛”。不要照搬它的句式和书面词，不要逐句替换同义词。先按英文原文和整页语境自己重说；只有拿不准具体指什么时，才看直译稿确认。

动笔前先把整页读一遍：每段是谁说的，在对谁说，什么情绪，前后怎么接。然后别盯着英文词句，想“这个人在这个场合会怎么用中文说这句话”，直接写最终的中文。

- 长句拆短，日常词优先。能直接说动作，就别绕成“是……的”“进行……”“受到……的威胁”这类句子。可有可无的修饰和重复可以删。
- 可以换比喻、改说法、省略细节。只要人物、态度和剧情方向没跑偏，不必逐字逐信息对应。英文里绕口的说法，用中文里现成的说法重讲。
- 让上下段接得上。上一句问，下一句就答。相邻两段如果意思重复，后一段改成更短的回声、语气或补充，不要连续两个完整的同义回答。日记和旁白可以短、冷、像心里记下的事。
- 人物说人话，但别全一个腔。根据身份、年龄、情绪和关系选词；别堆网络热词、卖萌、夸张感叹，也别拿书面成语撑气势。
- 普通物品、动作拿不准，就用最常见的说法，不生造词。拿不准词义时，以直译稿核对具体所指，不能写成另一个意思。人名、地名、组织名必须沿用下面给出的译名，不要擅自换名。固定译名优先于直译稿里的任何不同写法；两者不一致时，一律按固定译名表改过来。
- 译文不要把整段台词再用引号包起来；只有原文本身就是引用时才保留引号。
- 只输出改好的中文，不解释、不总结。输出恰好 {n} 段，每段一行，以 [01] 这样的两位编号开头，段内不换行。不得合并、拆分或漏段。
"""


def build_rewrite_system_prompt(expected_count: int) -> str:
    """把系统提示里的段数占位符替换成本页的实际段数。"""
    if expected_count <= 0:
        raise ValueError("expected_count 必须大于 0")
    return REWRITE_SYSTEM_PROMPT.format(n=expected_count)


_NUMBERED_LINE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\*\*)?[\[【](\d{1,3})[\]】](?:\*\*)?\s*[：:]?\s*(.+?)\s*$"
)


def split_paragraphs(text: str | None) -> list[str]:
    """按空行拆分工具约定的段落，去掉首尾空白和空段。"""
    if not text:
        return []
    return [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]


def build_rewrite_user_prompt(
    source_paragraphs: list[str],
    glossary: str = "",
    reference_paragraphs: list[str] | None = None,
) -> str:
    """生成重写的 user prompt。

    原文和初译分开编号。初译只作词义核对稿，不让模型拿它当需要润色的正文。
    编号使用两位数字，与解析器约定一致。
    """
    paragraphs = [part.strip() for part in source_paragraphs if part and part.strip()]
    if not paragraphs:
        raise ValueError("原文段落为空，无法重写")

    n = len(paragraphs)
    numbered = "\n\n".join(
        f"[{index:02d}] {paragraph}"
        for index, paragraph in enumerate(paragraphs, start=1)
    )
    glossary = (glossary or "").strip()
    glossary_block = ""
    if glossary:
        glossary_block = (
            "\n\n【本页译名参考（只沿用专名和已有称呼，其他措辞不要照抄）】\n"
            + glossary
        )

    prompt = (
        "下面是一页英文漫画的文字稿。请按规则直接重写成自然的中文漫画台词。"
        + glossary_block
        + f"\n\n输出恰好 {n} 段，每段另起一行，以 [01] 这样的两位编号开头。"
        + "段内不要换行。不得合并、删除或新增编号段落。只交中文。\n\n"
        + "【英文原文】\n"
        + numbered
    )
    references = [part.strip() for part in (reference_paragraphs or []) if part and part.strip()]
    if references:
        reference_numbered = "\n\n".join(
            f"[{index:02d}] {paragraph}"
            for index, paragraph in enumerate(references, start=1)
        )
        prompt += (
            "\n\n【第一遍直译稿（只核对词义，不要照搬句式）】\n"
            + reference_numbered
        )
    return prompt


def parse_rewrite_response(response_text: str, expected_count: int) -> list[str]:
    """解析 `[01] 台词` 格式的重写结果，并严格校验段落数量和编号。

    允许空行、Markdown 代码围栏和编号两侧的粗体符号。重复、缺失或
    多出编号都视为失败，让调用方重试或回退到第一遍译文。
    """
    if expected_count <= 0:
        raise ValueError("expected_count 必须大于 0")
    if not response_text or not response_text.strip():
        raise ValueError("重写结果为空")

    found: dict[int, str] = {}
    for raw_line in response_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip().lstrip("\ufeff")
        if not line or line.startswith("```"):
            continue
        match = _NUMBERED_LINE.match(line)
        if not match:
            raise ValueError(f"重写结果包含非编号行: {line[:60]}")
        number = int(match.group(1))
        if number in found:
            raise ValueError(f"重写结果编号重复: {number}")
        if not 1 <= number <= expected_count:
            raise ValueError(f"重写结果编号越界: {number}")
        found[number] = match.group(2).strip()

    if len(found) != expected_count:
        missing = [str(i) for i in range(1, expected_count + 1) if i not in found]
        raise ValueError(
            f"重写段落数不符: 期望 {expected_count}，实际 {len(found)}；缺少 {','.join(missing)}"
        )
    if any(not found[i] for i in range(1, expected_count + 1)):
        raise ValueError("重写结果存在空段落")
    return [found[i] for i in range(1, expected_count + 1)]


def apply_rewrite_to_blocks(summary: dict[str, Any] | None, rewritten: list[str]) -> int:
    """用重写后的段落按 reading_order 更新覆盖层 blocks 的译文。

    保留原始 blocks 的坐标、原文、类型等字段；没有匹配下标的 block 不动。
    返回实际更新的 block 数。
    """
    if not isinstance(summary, dict):
        return 0
    blocks = summary.get("blocks")
    if not isinstance(blocks, list):
        return 0

    updated = 0
    for block in blocks:
        if not isinstance(block, dict):
            continue
        order = block.get("reading_order", block.get("id"))
        if isinstance(order, bool) or not isinstance(order, int):
            continue
        if 1 <= order <= len(rewritten):
            block["translation"] = rewritten[order - 1]
            updated += 1
    return updated


def has_same_row_inversion(blocks: list[dict[str, Any]]) -> bool:
    """检测同一横排气泡是否被从右到左排序（明显违反左到右阅读顺序）。

    只比较纵向重叠超过较矮气泡一半的相邻块。跨栏、上下不同排的块不会触发；
    这是第一遍结构的兜底检查，不试图替代对多栏布局的理解。
    """
    ordered = sorted(
        (b for b in blocks if isinstance(b, dict) and isinstance(b.get("reading_order"), int)),
        key=lambda b: b["reading_order"],
    )
    for previous, current in zip(ordered, ordered[1:]):
        pb, cb = previous.get("bbox"), current.get("bbox")
        if not (isinstance(pb, (list, tuple)) and isinstance(cb, (list, tuple)) and len(pb) == 4 and len(cb) == 4):
            continue
        try:
            px1, py1, px2, py2 = map(float, pb)
            cx1, cy1, cx2, cy2 = map(float, cb)
        except (TypeError, ValueError):
            continue
        previous_height = py2 - py1
        current_height = cy2 - cy1
        shorter = min(previous_height, current_height)
        if shorter <= 0:
            continue
        overlap = max(0.0, min(py2, cy2) - max(py1, cy1))
        if overlap / shorter >= 0.5 and cx1 < px1 - 20:
            return True
    return False
