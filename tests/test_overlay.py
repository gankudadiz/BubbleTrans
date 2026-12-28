import os
import tempfile
import unittest
from unittest import mock

from engine.llm import LLMEngine
from ui.overlay import render_overlay
from utils.cache import TranslationCache


SAMPLE_RESPONSE = """<原文>
Hello

World
</原文>
<中文>
你好

世界
</中文>
<位置>
1|dialogue|100,200,300,400
2|narration|500,100,800,220
</位置>
<总结>
<剧情>
测试剧情
</剧情>
<备注>
测试备注
</备注>
</总结>"""


class OverlayIntegrationTests(unittest.TestCase):
    def test_position_parser(self):
        engine = LLMEngine.__new__(LLMEngine)
        origin, translated, summary = engine._parse_response(SAMPLE_RESPONSE, "简体中文")
        self.assertEqual(origin, "Hello\n\nWorld")
        self.assertEqual(translated, "你好\n\n世界")
        blocks = summary["blocks"]
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0]["bbox"], [100, 200, 300, 400])
        self.assertEqual(blocks[1]["type"], "narration")

    def test_position_snippets_repair_order(self):
        response = """<原文>
First line

Second line

Third line
</原文>
<中文>
第一行

第二行

第三行
</中文>
<位置>
3|dialogue|500,500,800,600|Third line
1|dialogue|100,100,300,200|First line
2|dialogue|300,300,600,400|Second line
</位置>
<总结>
<剧情>
测试
</剧情>
<备注>
无
</备注>
</总结>"""
        engine = LLMEngine.__new__(LLMEngine)
        _, _, summary = engine._parse_response(response, "简体中文")
        blocks = summary["blocks"]
        self.assertEqual([b["original"] for b in blocks], ["First line", "Second line", "Third line"])
        self.assertEqual(blocks[0]["bbox"], [100, 100, 300, 200])
        self.assertEqual(blocks[1]["bbox"], [300, 300, 600, 400])
        self.assertEqual(blocks[2]["bbox"], [500, 500, 800, 600])

    def test_cache_roundtrip_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = os.path.join(tmp, "translation_cache.json")
            cache = TranslationCache(cache_path=cache_path)
            blocks = [{
                "id": 1,
                "type": "dialogue",
                "original": "Hello",
                "translation": "你好",
                "bbox": [100, 200, 300, 400],
                "reading_order": 1,
            }]
            cache.set("test.jpg", 12345, {
                "original": "Hello",
                "translated": "你好",
                "summary": {"plot": "测试", "notes": "", "blocks": blocks},
            })
            entry = cache.get("test.jpg", 12345)
            self.assertIsNotNone(entry)
            self.assertEqual(entry["summary"]["blocks"], blocks)
            cache.close()

    def test_overlay_renders(self):
        overlay = render_overlay(800, 1200, [{
            "translation": "你好",
            "type": "dialogue",
            "bbox": [100, 100, 400, 200],
        }], {
            "font_px": 44,
            "font_reference_height": 3057,
            "min_font_px": 10,
            "card_size": "text",
            "font_reference": "height",
            "page_font": True,
        })
        self.assertEqual(overlay.size, (800, 1200))
        self.assertEqual(overlay.mode, "RGBA")

    def test_short_sfx_is_skipped_but_long_sfx_is_not(self):
        settings = {
            "font_px": 44,
            "font_reference_height": 3057,
            "min_font_px": 10,
            "card_size": "text",
            "font_reference": "height",
            "page_font": True,
        }
        short_overlay = render_overlay(800, 1200, [{
            "translation": "BAM",
            "type": "sfx",
            "bbox": [100, 100, 400, 200],
        }], settings)
        self.assertEqual(short_overlay.getchannel("A").getextrema()[1], 0)

        long_overlay = render_overlay(800, 1200, [{
            "translation": "这是一段被模型误标成拟声词的长旁白。",
            "type": "sfx",
            "bbox": [100, 100, 600, 300],
        }], settings)
        self.assertGreater(long_overlay.getchannel("A").getextrema()[1], 0)

    def test_overlay_is_centered(self):
        overlay = render_overlay(800, 1200, [{
            "translation": "你好",
            "type": "dialogue",
            "bbox": [100, 100, 400, 200],
        }], {
            "font_px": 44,
            "font_reference_height": 3057,
            "min_font_px": 10,
            "card_size": "text",
            "font_reference": "height",
            "page_font": True,
        })
        box = overlay.getchannel("A").getbbox()
        self.assertIsNotNone(box)
        center_x = (box[0] + box[2]) / 2
        center_y = (box[1] + box[3]) / 2
        # bbox is normalized 0..1000, so the expected pixel center is (200, 180).
        self.assertLess(abs(center_x - 200), 25)
        self.assertLess(abs(center_y - 180), 25)


class OverlayCacheRefreshTests(unittest.TestCase):
    def _engine(self, overlay_enabled, cached):
        engine = LLMEngine.__new__(LLMEngine)
        engine.api_key = "test-key"
        engine.protocol = "openai"
        engine.client = object()
        engine.target_lang = "简体中文"
        engine.overlay_enabled = overlay_enabled
        engine.vision_max_side = 2400
        engine.fluency_rewrite_enabled = False
        engine.cache = mock.Mock()
        engine.cache.get.return_value = cached
        engine._build_system_prompt = mock.Mock(return_value="system")
        engine.encode_image = mock.Mock(return_value="base64")
        engine._translate_image_openai = mock.Mock(return_value=(
            "Hello",
            "你好",
            {"plot": "", "notes": "", "blocks": [{
                "id": 1,
                "type": "dialogue",
                "original": "Hello",
                "translation": "你好",
                "bbox": [100, 100, 300, 200],
                "reading_order": 1,
                "snippet": "Hello",
            }]},
        ))
        return engine

    def test_enabled_overlay_bypasses_cached_translation_without_positions(self):
        cached = {
            "original": "Hello",
            "translated": "你好",
            "summary": {"plot": "", "notes": "", "blocks": []},
        }
        with tempfile.NamedTemporaryFile(suffix=".png") as image:
            engine = self._engine(True, cached)
            origin, translated, summary = engine.translate_image(image.name)

        self.assertEqual((origin, translated), ("Hello", "你好"))
        self.assertEqual(summary["blocks"][0]["bbox"], [100, 100, 300, 200])
        self.assertFalse(engine.last_from_cache)
        engine._translate_image_openai.assert_called_once()
        engine._build_system_prompt.assert_called_once_with("简体中文", with_blocks=True)
        engine.encode_image.assert_called_once_with(
            image.name, max_size=2400, with_grid=True
        )

    def test_batch_translation_with_overlay_hidden_still_generates_positions(self):
        # 批量翻译、预翻译和当前页最终都调用 translate_image；
        # 隐藏遮罩不能改变请求内容，也不能跳过位置块校验。
        cached = {
            "original": "Hello",
            "translated": "你好",
            "summary": {"plot": "", "notes": "", "blocks": []},
        }
        with tempfile.NamedTemporaryFile(suffix=".png") as image:
            engine = self._engine(False, cached)
            origin, translated, summary = engine.translate_image(image.name)

        self.assertEqual((origin, translated), ("Hello", "你好"))
        self.assertEqual(summary["blocks"][0]["bbox"], [100, 100, 300, 200])
        self.assertFalse(engine.last_from_cache)
        engine._translate_image_openai.assert_called_once()
        engine._build_system_prompt.assert_called_once_with("简体中文", with_blocks=True)
        engine.encode_image.assert_called_once_with(
            image.name, max_size=2400, with_grid=True
        )

    def test_hidden_overlay_uses_valid_cached_translation_with_positions(self):
        cached = {
            "original": "Hello",
            "translated": "你好",
            "summary": {"plot": "", "notes": "", "blocks": [{
                "id": 1,
                "type": "dialogue",
                "original": "Hello",
                "translation": "你好",
                "bbox": [100, 100, 300, 200],
                "reading_order": 1,
                "snippet": "Hello",
            }]},
        }
        with tempfile.NamedTemporaryFile(suffix=".png") as image:
            engine = self._engine(False, cached)
            origin, translated, summary = engine.translate_image(image.name)

        self.assertEqual((origin, translated), ("Hello", "你好"))
        self.assertEqual(summary["blocks"][0]["bbox"], [100, 100, 300, 200])
        self.assertTrue(engine.last_from_cache)
        engine._translate_image_openai.assert_not_called()


if __name__ == "__main__":
    unittest.main()
