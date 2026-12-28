import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtWidgets import QApplication

from ui.page_wheel import PageWheelPopup
from ui.screen_mode import (
    screen_is_portrait,
    should_use_portrait_mode,
    window_state_is_reader_maximized,
)


class _FakeScreen:
    def __init__(self, orientation=None, width=1920, height=1080):
        self._orientation = orientation
        self._geometry = QRect(0, 0, width, height)

    def orientation(self):
        return self._orientation

    def geometry(self):
        return self._geometry


class ScreenModeTests(unittest.TestCase):
    def test_explicit_portrait_orientations(self):
        self.assertTrue(screen_is_portrait(_FakeScreen(Qt.ScreenOrientation.PortraitOrientation)))
        self.assertTrue(
            screen_is_portrait(_FakeScreen(Qt.ScreenOrientation.InvertedPortraitOrientation))
        )
        self.assertFalse(screen_is_portrait(_FakeScreen(Qt.ScreenOrientation.LandscapeOrientation)))
        self.assertFalse(
            screen_is_portrait(_FakeScreen(Qt.ScreenOrientation.InvertedLandscapeOrientation))
        )

    def test_primary_orientation_falls_back_to_geometry(self):
        self.assertTrue(
            screen_is_portrait(
                _FakeScreen(Qt.ScreenOrientation.PrimaryOrientation, 1080, 1920)
            )
        )
        self.assertFalse(
            screen_is_portrait(
                _FakeScreen(Qt.ScreenOrientation.PrimaryOrientation, 1920, 1080)
            )
        )

    def test_none_screen_is_not_portrait(self):
        self.assertFalse(screen_is_portrait(None))

    def test_maximized_and_fullscreen_are_reader_states(self):
        self.assertTrue(
            window_state_is_reader_maximized(Qt.WindowState.WindowMaximized)
        )
        self.assertTrue(
            window_state_is_reader_maximized(Qt.WindowState.WindowFullScreen)
        )
        self.assertFalse(window_state_is_reader_maximized(Qt.WindowState.WindowNoState))
        self.assertFalse(
            window_state_is_reader_maximized(Qt.WindowState.WindowMinimized)
        )

    def test_portrait_requires_both_portrait_screen_and_maximized_window(self):
        portrait = _FakeScreen(Qt.ScreenOrientation.PortraitOrientation)
        landscape = _FakeScreen(Qt.ScreenOrientation.LandscapeOrientation)
        self.assertTrue(
            should_use_portrait_mode(portrait, Qt.WindowState.WindowMaximized)
        )
        self.assertFalse(
            should_use_portrait_mode(portrait, Qt.WindowState.WindowNoState)
        )
        self.assertFalse(
            should_use_portrait_mode(landscape, Qt.WindowState.WindowMaximized)
        )


class PageWheelPopupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.popup = PageWheelPopup()
        self.committed = []
        self.closed = []
        self.popup.page_committed.connect(self.committed.append)
        self.popup.closed.connect(lambda: self.closed.append(True))

    def tearDown(self):
        self.popup.close()
        self.popup.deleteLater()
        self.app.processEvents()

    def test_open_sets_preview_and_visible_neighbor_numbers(self):
        self.popup.open_at(4, 10)
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.popup.preview_index, 4)
        self.assertEqual(
            [label.text() for label in self.popup._labels],
            ["3", "4", "5", "6", "7"],
        )

    def test_preview_is_clamped_to_available_pages(self):
        self.popup.open_at(9, 10)
        self.popup._set_preview(99)
        self.assertEqual(self.popup.preview_index, 9)
        self.popup._set_preview(-5)
        self.assertEqual(self.popup.preview_index, 0)

    def test_preview_only_commits_after_changed(self):
        self.popup.open_at(4, 10)
        self.popup._commit_if_changed()
        self.assertEqual(self.committed, [])
        self.assertTrue(self.popup.isVisible())

        self.popup._set_preview(6)
        self.popup._commit_if_changed()
        self.assertEqual(self.committed, [6])
        self.assertFalse(self.popup.isVisible())

    def test_close_does_not_commit(self):
        self.popup.open_at(4, 10)
        self.popup._set_preview(7)
        self.popup.close_popup()
        self.assertEqual(self.committed, [])
        self.assertEqual(self.closed, [True])
        self.assertFalse(self.popup.isVisible())


if __name__ == "__main__":
    unittest.main()
