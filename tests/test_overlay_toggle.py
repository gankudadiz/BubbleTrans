import os
import sys
import unittest
from types import MethodType, SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import ui.window as window_module
from ui.window import MainWindow


class _Toggle:
    def __init__(self, checked):
        self.checked = bool(checked)

    def isChecked(self):
        return self.checked

    def setChecked(self, checked):
        self.checked = bool(checked)


class OverlayToggleFlowTests(unittest.TestCase):
    def _window(self, checked=True, translated_text="你好", blocks=None):
        window = SimpleNamespace(
            overlay_toggle=_Toggle(checked),
            translated_text=translated_text,
            current_blocks=list(blocks or []),
            _apply_overlay=mock.Mock(),
            status_bar=SimpleNamespace(showMessage=mock.Mock()),
        )
        window._confirm_disable_overlay = MethodType(
            MainWindow._confirm_disable_overlay, window
        )
        return window

    def test_enabling_overlay_shows_existing_blocks_without_translation(self):
        blocks = [{"translation": "你好", "bbox": [1, 2, 3, 4]}]
        window = self._window(checked=False, blocks=blocks)
        with mock.patch.object(window_module, "save_config") as save_config, \
                mock.patch.object(window_module, "llm_engine") as llm_engine, \
                mock.patch.object(window_module.QMessageBox, "question") as question:
            MainWindow._on_overlay_toggled(window, True)

        save_config.assert_called_once_with({"overlay_enabled": True})
        self.assertTrue(llm_engine.overlay_enabled)
        window._apply_overlay.assert_called_once()
        question.assert_not_called()
        window.status_bar.showMessage.assert_not_called()
        # 页面没有任何翻译控制器，若触发翻译会直接抛 AttributeError。

    def test_enabling_overlay_with_old_cache_only_hints_and_never_retranslates(self):
        window = self._window(checked=False, blocks=[])
        with mock.patch.object(window_module, "save_config"), \
                mock.patch.object(window_module, "llm_engine"), \
                mock.patch.object(window_module.QMessageBox, "question") as question:
            MainWindow._on_overlay_toggled(window, True)

        window._apply_overlay.assert_called_once()
        question.assert_not_called()
        message = window.status_bar.showMessage.call_args.args[0]
        self.assertIn("缓存缺少图上位置", message)
        self.assertIn("重新翻译本页", message)

    def test_disabling_overlay_warns_and_hides_when_confirmed(self):
        window = self._window(checked=True)
        with mock.patch.object(window_module, "save_config") as save_config, \
                mock.patch.object(window_module, "llm_engine") as llm_engine, \
                mock.patch.object(
                    window_module.QMessageBox,
                    "question",
                    return_value=window_module.QMessageBox.StandardButton.Yes,
                ) as question:
            MainWindow._on_overlay_toggled(window, False)

        question.assert_called_once()
        warning = question.call_args.args[2]
        self.assertIn("只会隐藏遮罩", warning)
        self.assertIn("仍会一并生成并缓存文字位置", warning)
        self.assertIn("无需重新翻译", warning)
        save_config.assert_called_once_with({"overlay_enabled": False})
        self.assertFalse(llm_engine.overlay_enabled)
        window._apply_overlay.assert_called_once()

    def test_disabling_overlay_cancel_keeps_it_enabled_and_visible(self):
        window = self._window(checked=True)
        with mock.patch.object(window_module, "save_config") as save_config, \
                mock.patch.object(window_module, "llm_engine") as llm_engine, \
                mock.patch.object(
                    window_module.QMessageBox,
                    "question",
                    return_value=window_module.QMessageBox.StandardButton.No,
                ) as question:
            llm_engine.overlay_enabled = "unchanged"
            MainWindow._on_overlay_toggled(window, False)

        question.assert_called_once()
        self.assertTrue(window.overlay_toggle.isChecked())
        save_config.assert_not_called()
        self.assertEqual(llm_engine.overlay_enabled, "unchanged")
        window._apply_overlay.assert_not_called()


if __name__ == "__main__":
    unittest.main()
