import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from engine.context import ContextEngine


class FakeDB:
    def __init__(self, rows):
        self._rows = rows

    def get_page_range(self, folder_path, start, end):
        return [r for r in self._rows if start <= r["page_index"] <= end]


def make_engine():
    rows = [
        {"page_index": i, "plot": "剧情" * 30 + f"页{i}"}
        for i in range(6)
    ]
    return ContextEngine(FakeDB(rows))


class BuildContextTests(unittest.TestCase):
    def test_truncation_keeps_most_recent_pages(self):
        # 当前页 0-based=6，窗口为 page_index 1..5，预算只够约 3 页：
        # 应保留最近的 3、4、5（展示为第4/5/6页），省略更早的。
        text = make_engine().build_context("f", 6, window_size=5, max_chars=200)
        self.assertIn("（更早的剧情已省略）", text)
        self.assertIn("第6页", text)
        self.assertIn("第5页", text)
        self.assertIn("第4页", text)
        self.assertNotIn("第2页", text)
        self.assertNotIn("第3页", text)
        # 保留部分仍按页码升序排列
        self.assertLess(text.index("第4页"), text.index("第6页"))
        self.assertLess(text.index("（更早的剧情已省略）"), text.index("第4页"))

    def test_page_label_is_one_based(self):
        text = make_engine().build_context("f", 1, window_size=5, max_chars=800)
        self.assertIn("第1页", text)
        self.assertNotIn("第0页", text)

    def test_no_omission_note_when_everything_fits(self):
        text = make_engine().build_context("f", 3, window_size=5, max_chars=800)
        self.assertNotIn("已省略", text)

    def test_returns_none_when_nearest_page_alone_exceeds_budget(self):
        text = make_engine().build_context("f", 6, window_size=5, max_chars=10)
        self.assertIsNone(text)


if __name__ == "__main__":
    unittest.main()
