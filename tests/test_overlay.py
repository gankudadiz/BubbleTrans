import os
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
