import hashlib
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import utils.archive as archive
import ui.file_browser as file_browser_module
from ui.file_browser import FileBrowser

from PyQt6.QtWidgets import QApplication, QMessageBox


class ArchiveNestedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_root = os.path.join(self.tmp.name, "cache")
        os.makedirs(self.cache_root, exist_ok=True)

        def cache_dir_for(path):
            name = hashlib.md5(path.encode("utf-8")).hexdigest()[:12]
            return os.path.join(self.cache_root, f"arc_{name}")

        self.patches = [
            mock.patch.object(archive, "get_archive_cache_dir", side_effect=cache_dir_for),
            mock.patch.object(archive, "_get_archive_cache_dir", side_effect=cache_dir_for),
            mock.patch.object(archive, "prune_archive_caches", return_value=0),
            mock.patch.object(file_browser_module, "add_recent_folder", return_value=None),
            mock.patch.object(file_browser_module, "save_last_position", return_value=None),
            mock.patch.object(file_browser_module, "get_last_position", return_value=-1),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def _make_zip(self, name, members):
        path = os.path.join(self.tmp.name, name)
        with zipfile.ZipFile(path, "w") as zf:
            for member, data in members.items():
                zf.writestr(member, data)
        return path

    def test_nested_cbz_extracts_and_reuses_cache(self):
        cbz = self._make_zip("nested.cbz", {
            "book/ch1/001.jpg": b"a",
            "book/ch1/002.jpg": b"b",
            "book/ch2/001.jpg": b"c",
            "book/readme.txt": b"not an image",
        })

        ok, error = archive.validate_archive(cbz)
        self.assertTrue(ok, error)

        cache_dir, images = archive.extract_to_temp(cbz)
        self.assertEqual(len(images), 3)
        self.assertEqual(images[0], "book/ch1/001.jpg")
        self.assertTrue(os.path.isfile(os.path.join(cache_dir, images[0])))

        # 第二次打开同一嵌套压缩包应复用缓存，而不是重新解压
        _, images_again = archive.extract_to_temp(cbz)
        self.assertEqual(images, images_again)

    def test_rejects_unsupported_and_invalid_files(self):
        rar_path = os.path.join(self.tmp.name, "book.rar")
        with open(rar_path, "wb") as f:
            f.write(b"Rar!")
        ok, error = archive.validate_archive(rar_path)
        self.assertFalse(ok)
        self.assertIn("不支持的文件格式", error)

        corrupt_cbz = os.path.join(self.tmp.name, "corrupt.cbz")
        with open(corrupt_cbz, "wb") as f:
            f.write(b"not a zip")
        ok, error = archive.validate_archive(corrupt_cbz)
        self.assertFalse(ok)
        self.assertIn("不是有效的 ZIP/CBZ", error)

        empty_cbz = self._make_zip("empty.cbz", {"book/readme.txt": b"no images"})
        ok, error = archive.validate_archive(empty_cbz)
        self.assertFalse(ok)
        self.assertIn("没有可识别的图片", error)

    def test_file_browser_lists_nested_pages_and_keeps_state_on_failure(self):
        cbz = self._make_zip("nested.cbz", {
            "book/ch1/001.jpg": b"a",
            "book/ch1/002.jpg": b"b",
            "book/ch2/001.jpg": b"c",
        })
        rar_path = os.path.join(self.tmp.name, "book.rar")
        with open(rar_path, "wb") as f:
            f.write(b"Rar!")

        warnings = []
        with mock.patch.object(QMessageBox, "warning", side_effect=lambda parent, title, text: warnings.append((title, text))):
            browser = FileBrowser()
            self.assertTrue(browser._load_source(cbz))
            self.assertEqual(browser.files_count(), 3)
            self.assertEqual(browser.file_list.item(0).text(), "book/ch1/001.jpg")
            self.assertEqual(browser.file_list.item(1).text(), "002.jpg")

            first_path = browser.file_path_at(0)
            self.assertIsNotNone(first_path)
            self.assertTrue(os.path.isfile(first_path))

            source_before = browser.current_source_path
            count_before = browser.files_count()
            self.assertFalse(browser._load_source(rar_path))
            self.assertEqual(browser.current_source_path, source_before)
            self.assertEqual(browser.files_count(), count_before)
            self.assertEqual(len(warnings), 1)
            self.assertIn("不支持的格式", warnings[0][0])


if __name__ == "__main__":
    unittest.main()
