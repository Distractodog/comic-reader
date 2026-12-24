"""Clicks, keys and movements measured from Cover. Run: python -m unittest discover tests"""
import time
import unittest
from pathlib import Path

import test_tags_and_mcp as base
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent, QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QScrollArea, QWidget
import bookshelf
import motion
import themes
from main_window import MainWindow
from scroll_bar import OverlayScrollBar
from smooth_scroll import SmoothWheelScroller

setUpModule = base.setUpModule
LEFT = Qt.MouseButton.LeftButton


class Window(unittest.TestCase):
    def setUp(self):
        self.w = w = MainWindow()
        self.addCleanup(w.close)
        w._ask_completed_comic_open = lambda title: True     # no question in the way
        w.resize(1366, 768)
        w.show()
        base.spin(0.6)
        self.shelf = w._bookshelf

    def enter(self):
        comic = next(c for c in self.w._library.get_all_comics() if "Alpha 1" in c.file_path)
        self.shelf._show_comics(str(Path(comic.file_path).parent))
        return comic


class LikeCover(Window):
    def test_a_search_goes_through_the_library_wherever_it_begins(self):
        comic = self.enter()
        for page in (self.shelf.show_bookmarks, self.shelf.show_currently_reading):
            page()
            base.spin(0.6)
            self.shelf.search("Alpha 1")
            base.spin(1.0)
            self.assertIn(comic.id, self.shelf._comic_tiles)

    def test_tiles_keep_their_size_and_place(self):
        self.enter()
        base.spin(1.0)
        tiles, room = self.shelf._ordered_tiles, self.shelf._scroll.viewport().width()
        self.assertEqual((tiles[0].width(), tiles[0].height()), (176, 312))
        self.assertEqual(self.shelf._last_n_cols, (room - 64) // 180)
        place = [t.mapTo(self.shelf._grid_widget, QPoint(0, 0)) for t in tiles[:2]]
        self.assertEqual([(p.x(), p.y()) for p in place], [(32, 32), (212, 32)])

    def test_a_tile_opens_on_release_and_only_inside(self):
        self.enter()
        base.spin(1.0)
        tile, opened = self.shelf._ordered_tiles[0], []
        self.shelf.comic_opened.disconnect()
        self.shelf.comic_opened.connect(opened.append)
        QTest.mousePress(tile, LEFT, pos=QPoint(80, 100))
        base.spin(0.06)
        self.assertEqual((opened, tile._scale), ([], 0.9725))
        QTest.mouseMove(tile, QPoint(400, 100))
        self.assertFalse(tile._hovered)
        QTest.mouseRelease(tile, LEFT, pos=QPoint(400, 100))
        self.assertEqual(opened, [])
        base.spin(0.5)
        self.assertEqual(tile._scale, 1.0)
        QTest.mousePress(tile, LEFT, pos=QPoint(80, 100))
        QTest.mouseRelease(tile, LEFT, pos=QPoint(80, 100))
        self.assertEqual(len(opened), 1)

    def test_a_new_page_waits_then_comes_up_from_below(self):
        began = time.monotonic()
        self.enter()
        shelf, seen = self.shelf, []
        while time.monotonic() - began < 0.9:
            base.spin(0.005)
            seen.append((time.monotonic() - began, shelf._nav_overlay.isVisible(), shelf._grid_widget.y()))
        leave, come = motion.PAGE_LEAVE_MS / 1000, (motion.PAGE_LEAVE_MS + motion.PAGE_EMPTY_MS) / 1000
        early = [s for s in seen if s[0] < leave - 0.03]
        self.assertTrue(all(s[1] and s[2] >= 500 for s in early), early)
        empty = [s for s in seen if leave + 0.04 < s[0] < come - 0.03]      # only the ground
        self.assertTrue(empty and all(not s[1] and s[2] >= 500 for s in empty), empty)
        late = [s for s in seen if s[0] > come + 0.06]
        self.assertFalse(any(s[1] for s in late))
        self.assertTrue(all(a[2] >= b[2] for a, b in zip(late, late[1:])))
        self.assertLess(late[0][2], motion.PAGE_IN_WAY)
        self.assertEqual(late[-1][2], 0)

    def test_keys_move_a_frame_through_the_grid(self):
        self.enter()
        base.spin(1.0)
        shelf = self.shelf
        self.assertFalse(shelf._focus_shown)
        shelf._scroll.setFocus(Qt.FocusReason.TabFocusReason)
        base.spin(0.05)
        self.assertTrue(shelf._focus_shown)
        QTest.keyClick(shelf._scroll, Qt.Key.Key_Right)
        self.assertEqual(shelf._focus_at, 1)
        frame, tile = shelf._focus_frame, shelf._ordered_tiles[1]
        self.assertEqual(frame.size(), tile.size().grownBy(bookshelf.QMargins(2, 2, 2, 2)))
        QTest.keyClick(shelf._scroll, Qt.Key.Key_End)
        self.assertEqual(shelf._focus_at, len(shelf._ordered_tiles) - 1)
        QTest.keyClick(shelf._scroll, Qt.Key.Key_Home)
        self.assertEqual((shelf._focus_at, shelf._scroll.verticalScrollBar().value()), (0, 0))

    def test_select_all_and_none(self):
        self.enter()
        base.spin(0.8)
        shelf, header = self.shelf, self.shelf._header
        header._select_btn.click()
        header._all_btn.click()
        self.assertEqual(len(shelf._selected_ids), len(shelf._comic_tiles))
        header._none_btn.click()
        self.assertEqual(len(shelf._selected_ids), 0)
        header._select_btn.click()
        self.assertFalse(shelf._selection_mode)

    def test_the_rail_opens_over_the_page(self):
        w = self.w
        x = w._content.x()
        w._sidebar.toggle_expanded()
        base.spin(0.45)
        self.assertEqual((w._sidebar._panel_w, w._content.x()), (312, x))
        w._on_escape()
        base.spin(0.25)
        self.assertEqual(w._sidebar._panel_w, 48)

    def test_a_click_beside_a_menu_only_closes_it(self):
        menu = themes.make_menu(self.shelf)
        menu.addAction("One")
        menu.popup(QPoint(300, 300))
        base.spin(0.05)
        beside = QPointF(-200, -100)
        menu.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, beside, QPointF(menu.pos()) + beside,
                                         Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        self.assertFalse(menu.isVisible())
        self.assertTrue(menu.testAttribute(Qt.WidgetAttribute.WA_NoMouseReplay))     # or Qt presses what is under it

    def test_a_click_beside_the_open_rail_only_closes_it(self):
        self.enter()
        base.spin(1.0)
        w, tile, opened = self.w, self.shelf._ordered_tiles[1], []
        self.shelf.comic_opened.disconnect()
        self.shelf.comic_opened.connect(opened.append)
        w._sidebar.toggle_expanded()
        base.spin(0.45)
        at = tile.mapTo(w, QPoint(170, 100))
        QTest.mouseClick(w.windowHandle(), LEFT, pos=at)
        base.spin(0.3)
        self.assertEqual((w._sidebar.is_open(), opened), (False, []))
        QTest.mouseClick(w.windowHandle(), LEFT, pos=at)
        self.assertEqual(len(opened), 1)

    def test_three_key_steps_reach_the_end_of_a_page(self):
        area = self.long_page(1351)
        glide = SmoothWheelScroller(area)
        for _ in range(3):
            self.assertTrue(glide.step(1))
            base.spin(motion.KEY_MS / 1000 + 0.1)
        self.assertEqual(area.verticalScrollBar().value(), 1351)
        self.assertFalse(glide.step(1))

    def test_the_scroll_line(self):
        area = self.long_page(2000)
        SmoothWheelScroller(area)
        line, bar = OverlayScrollBar(area), area.verticalScrollBar()
        base.spin(0.1)
        bar.setValue(300)
        base.spin(0.05)
        ground, y = area.grab().toImage(), int(line.thumb().center().y())
        self.assertNotEqual(ground.pixelColor(397, y), ground.pixelColor(390, y))
        turn = QWheelEvent(QPointF(8, 200), QPointF(8, 200), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                           Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(line, turn)
        base.spin(0.4)
        self.assertEqual(bar.value(), 380)
        QTest.mouseClick(line, LEFT, pos=QPoint(8, line.height() - 4))
        self.assertEqual(bar.value(), 380 + bar.pageStep())

    def long_page(self, hidden):
        area, page = QScrollArea(), QWidget()
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page.setFixedSize(300, 400 + hidden)
        area.setWidget(page)
        area.resize(400, 400)
        area.show()
        self.addCleanup(area.close)
        base.spin(0.1)
        return area


if __name__ == "__main__":
    unittest.main()
