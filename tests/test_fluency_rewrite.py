import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from engine.fluency import (
    apply_rewrite_to_blocks,
    build_rewrite_system_prompt,
    build_rewrite_user_prompt,
    has_same_row_inversion,
    parse_rewrite_response,
)
from engine.llm import LLMEngine, TranslationError


class RewritePromptAndParsingTests(unittest.TestCase):
    def test_prompt_separates_source_glossary_and_reference_draft(self):
        prompt = build_rewrite_user_prompt(
            ["One week ago.", "Ark M. The massive black site."],
            "方舟M Ark M；潘尼沃斯 Pennyworth",
            reference_paragraphs=["一周前。", "方舟M。那座巨型黑工地。"],
        )
        self.assertIn("[01] One week ago.", prompt)
        self.assertIn("[02] Ark M. The massive black site.", prompt)
        self.assertIn("输出恰好 2 段", prompt)
        self.assertIn("方舟M Ark M", prompt)
        self.assertIn("【第一遍直译稿（只核对词义，不要照搬句式）】", prompt)
        self.assertIn("[02] 方舟M。那座巨型黑工地。", prompt)

    def test_prompt_without_glossary_is_still_valid(self):
        prompt = build_rewrite_user_prompt(["I did."])
        self.assertIn("[01] I did.", prompt)
        self.assertIn("输出恰好 1 段", prompt)
        self.assertNotIn("本页译名参考", prompt)
        self.assertNotIn("第一遍直译稿", prompt)

    def test_parse_numbered_paragraphs_sorts_and_strips_markdown(self):
        raw = "\n**[02]** 第二句。\n\n[01] 第一句。\n"
        self.assertEqual(parse_rewrite_response(raw, 2), ["第一句。", "第二句。"])

    def test_parse_rejects_missing_duplicate_or_stray_lines(self):
        with self.assertRaises(ValueError):
            parse_rewrite_response("[01] 只有一段", 2)
        with self.assertRaises(ValueError):
            parse_rewrite_response("[01] 一\n[01] 二", 1)
        with self.assertRaises(ValueError):
            parse_rewrite_response("好的，改写如下：\n[01] 一", 1)
        with self.assertRaises(ValueError):
            parse_rewrite_response("[02] 越界", 1)

    def test_blocks_follow_reading_order_not_list_order(self):
        summary = {
            "blocks": [
                {"id": 2, "reading_order": 2, "translation": "旧二", "bbox": [1, 2, 3, 4]},
                {"id": 1, "reading_order": 1, "translation": "旧一", "bbox": [5, 6, 7, 8]},
            ]
        }
        changed = apply_rewrite_to_blocks(summary, ["新一", "新二"])
        self.assertEqual(changed, 2)
        self.assertEqual(summary["blocks"][0]["translation"], "新二")
        self.assertEqual(summary["blocks"][1]["translation"], "新一")
        self.assertEqual(summary["blocks"][0]["bbox"], [1, 2, 3, 4])

    def test_detects_right_to_left_order_inside_same_row(self):
        right_then_left = [
            {"reading_order": 1, "bbox": [200, 495, 550, 585]},
            {"reading_order": 2, "bbox": [60, 505, 180, 580]},
        ]
        self.assertTrue(has_same_row_inversion(right_then_left))
        left_then_right = list(reversed(right_then_left))
        left_then_right[0]["reading_order"], left_then_right[1]["reading_order"] = 1, 2
        self.assertFalse(has_same_row_inversion(left_then_right))
        # 上下两排/不同栏即使 x 回退也不应误报
        stacked = [
            {"reading_order": 1, "bbox": [700, 400, 850, 500]},
            {"reading_order": 2, "bbox": [100, 650, 350, 730]},
        ]
        self.assertFalse(has_same_row_inversion(stacked))


class RewriteFlowTests(unittest.TestCase):
    def _engine(self, enabled=True):
        engine = LLMEngine.__new__(LLMEngine)
        engine.fluency_rewrite_enabled = enabled
        engine.fluency_rewrite_glossary = "方舟M Ark M"
        engine.target_lang = "简体中文"
        engine.last_from_cache = False
        return engine

    def _sample(self):
        origin = "One week ago.\n\nArk M. The massive black site."
        translated = "一周前。\n\n方舟M。那座巨型黑工地。"
        summary = {
            "plot": "旧摘要",
            "notes": "Ark M 译作方舟M。",
            "blocks": [
                {"id": 1, "reading_order": 1, "translation": "一周前。"},
                {"id": 2, "reading_order": 2, "translation": "方舟M。那座巨型黑工地。"},
            ],
        }
        return origin, translated, summary

    def test_rewrite_uses_source_with_draft_only_as_reference_and_updates_blocks(self):
        engine = self._engine()
        origin, translated, summary = self._sample()
        engine._complete_text = mock.Mock(return_value="[01] 一周前。\n[02] 方舟M。那座巨型秘密基地。")

        final = engine.rewrite_for_fluency(origin, translated, summary)

        self.assertEqual(final, "一周前。\n\n方舟M。那座巨型秘密基地。")
        self.assertEqual(summary["blocks"][1]["translation"], "方舟M。那座巨型秘密基地。")
        self.assertEqual(summary["plot"], "旧摘要")
        call = engine._complete_text.call_args
        system_prompt, user_prompt = call.args
        self.assertEqual(system_prompt, build_rewrite_system_prompt(2))
        self.assertIn("输出恰好 2 段", system_prompt)
        self.assertNotIn("{n}", system_prompt)
        self.assertIn("Ark M. The massive black site.", user_prompt)
        self.assertIn("方舟M Ark M", user_prompt)
        self.assertIn("第一遍直译稿", user_prompt)
        self.assertIn("方舟M。那座巨型黑工地。", user_prompt)
        self.assertNotIn("初译备注", user_prompt)  # 固定译名优先时不混入逐页备注

    def test_unconfigured_glossary_falls_back_to_first_pass_notes(self):
        engine = self._engine()
        engine.fluency_rewrite_glossary = ""
        origin, translated, summary = self._sample()
        engine._complete_text = mock.Mock(return_value="[01] 一周前。\n[02] 方舟M，一座秘密基地。")
        engine.rewrite_for_fluency(origin, translated, summary)
        user_prompt = engine._complete_text.call_args.args[1]
        self.assertIn("初译备注", user_prompt)
        self.assertIn("Ark M 译作方舟M。", user_prompt)

    def test_malformed_first_attempt_is_retried_once(self):
        engine = self._engine()
        origin, translated, summary = self._sample()
        engine._complete_text = mock.Mock(
            side_effect=["我直接给两段中文，但不按编号", "[01] 一周前。\n[02] 方舟M，一座秘密基地。"]
        )
        with self.assertLogs("BubbleTrans", level="WARNING"):
            final = engine.rewrite_for_fluency(origin, translated, summary)
        self.assertEqual(final, "一周前。\n\n方舟M，一座秘密基地。")
        self.assertEqual(engine._complete_text.call_count, 2)

    def test_rewrite_failure_falls_back_to_first_pass_and_keeps_blocks(self):
        engine = self._engine()
        origin, translated, summary = self._sample()
        engine._complete_text = mock.Mock(side_effect=["坏输出", "还是坏输出"])
        with self.assertLogs("BubbleTrans", level="WARNING"):
            final = engine.rewrite_for_fluency(origin, translated, summary)
        self.assertEqual(final, translated)
        self.assertEqual(summary["blocks"][1]["translation"], "方舟M。那座巨型黑工地。")

    def test_disabled_or_non_simplified_chinese_does_not_call_model(self):
        origin, translated, summary = self._sample()
        for enabled, lang in [(False, "简体中文"), (True, "English")]:
            engine = self._engine(enabled=enabled)
            engine.target_lang = lang
            engine._complete_text = mock.Mock()
            self.assertEqual(engine.rewrite_for_fluency(origin, translated, summary), translated)
            engine._complete_text.assert_not_called()

    def test_count_mismatch_in_first_pass_skips_rewrite(self):
        engine = self._engine()
        engine._complete_text = mock.Mock()
        summary = {"blocks": [], "notes": ""}
        with self.assertLogs("BubbleTrans", level="WARNING"):
            out = engine.rewrite_for_fluency("One.\n\nTwo.", "只有一段", summary)
        self.assertEqual(out, "只有一段")
        engine._complete_text.assert_not_called()

    def test_apply_wrapper_swallows_unexpected_rewrite_exception(self):
        engine = self._engine()
        origin, translated, summary = self._sample()
        engine.rewrite_for_fluency = mock.Mock(side_effect=RuntimeError("boom"))
        with self.assertLogs("BubbleTrans", level="WARNING"):
            result = engine._apply_fluency_rewrite((origin, translated, summary))
        self.assertEqual(result, (origin, translated, summary))

    def test_structure_check_rejects_missing_or_duplicate_blocks(self):
        engine = self._engine()
        engine.overlay_enabled = True
        valid = (
            "One.\n\nTwo.",
            "一。\n\n二。",
            {"blocks": [{"reading_order": 1}, {"reading_order": 2}]},
        )
        self.assertTrue(engine._translation_structure_ok(valid))
        missing = ("One.\n\nTwo.", "一。\n\n二。", {"blocks": [{"reading_order": 1}]})
        self.assertFalse(engine._translation_structure_ok(missing))
        duplicate = ("One.\n\nTwo.", "一。\n\n二。", {"blocks": [{"reading_order": 1}, {"reading_order": 1}]})
        self.assertFalse(engine._translation_structure_ok(duplicate))
        mismatch = ("One.\n\nTwo.", "只有一段。", {"blocks": [{"reading_order": 1}, {"reading_order": 2}]})
        self.assertFalse(engine._translation_structure_ok(mismatch))
        reversed_row = (
            "Right.\n\nLeft.",
            "右。\n\n左。",
            {"blocks": [
                {"reading_order": 1, "bbox": [200, 495, 550, 585]},
                {"reading_order": 2, "bbox": [60, 505, 180, 580]},
            ]},
        )
        # 同排倒序只是启发式线索：多格拼贴页可能误判，不能据此拒绝整页
        self.assertTrue(engine._translation_structure_ok(reversed_row))
        engine.overlay_enabled = False
        # 位置数据始终随翻译生成，显示开关不影响结构校验
        self.assertFalse(engine._translation_structure_ok(("One.\n\nTwo.", "一。\n\n二。", {"blocks": []})))

    def test_invalid_cache_fallback_is_ignored(self):
        engine = self._engine()
        engine.overlay_enabled = True
        engine.cache = mock.Mock()
        engine.cache.get_fallback.return_value = {
            "original": "One.\n\nTwo.",
            "translated": "一。\n\n二。",
            "summary": {"blocks": [{"reading_order": 1}]},
        }
        with self.assertLogs("BubbleTrans", level="WARNING"):
            self.assertIsNone(engine._try_cache_fallback("page.jpg"))
        self.assertFalse(engine.last_from_cache)


class ResponseRecoveryTests(unittest.TestCase):
    def _engine(self):
        return LLMEngine.__new__(LLMEngine)

    def test_recovers_when_model_omits_closing_source_and_translation_tags(self):
        raw = """<原文>
All right, let's go.
Ouch!

<中文>
行了，我们走。
呃啊！

<位置>
1|dialogue|100,100,200,200|All right, let's go.
2|dialogue|100,300,200,400|Ouch!

<总结>
<剧情>两人动身。</剧情>
<备注>无。</备注>
</总结>"""
        with self.assertLogs("BubbleTrans", level="INFO"):
            origin, translated, summary = self._engine()._parse_response(raw, "简体中文")
        self.assertEqual(origin, "All right, let's go.\n\nOuch!")
        self.assertEqual(translated, "行了，我们走。\n\n呃啊！")
        self.assertEqual([b["reading_order"] for b in summary["blocks"]], [1, 2])

    def test_does_not_accept_reply_truncated_inside_translation(self):
        raw = "<原文>\nHello there.\n\n<中文>\n你好，"
        with self.assertRaises(TranslationError):
            self._engine()._parse_response(raw, "简体中文")


if __name__ == "__main__":
    unittest.main()
