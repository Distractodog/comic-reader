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


class NewRound(Window):
    """Past the end, the edges on a folder, the search box and the bar while selecting."""

    def scroller(self, height=3000):
        area = QScrollArea()
        self.addCleanup(area.close)
        inside = QWidget()
        inside.setFixedSize(200, height)
        area.setWidget(inside)
        area.resize(300, 700)
        area.show()
        glide = SmoothWheelScroller(area)
        self.moves = []
        glide.shift = self.moves.append
        glide._real = type("Fingers", (), {"now": lambda s: True})()
        return area, glide

    def test_a_flick_into_the_end_runs_past_it_and_comes_back(self):
        area, glide = self.scroller()
        bar = area.verticalScrollBar()
        bar.setValue(bar.maximum())
        glide._place = float(bar.maximum())
        for speed, share in ((1200, 0.48), (2300, 0.74), (6000, 1.0)):
            self.moves.clear()
            glide.fingers._way, glide.fingers._long, glide.fingers._passed = 500.0, 1.0, 0.1
            glide.fingers.pace = lambda v=speed: v
            glide._go(5.0, False)
            base.spin(0.6)
            self.assertAlmostEqual(min(self.moves) / -70, share, delta=0.04)
            self.assertEqual((self.moves[-1], bar.value()), (0.0, bar.maximum()))
            self.assertEqual(glide._shifted, 0.0)
            del glide.fingers.pace

    def test_a_swing_that_meets_the_end_is_fast_there(self):
        import touchpad
        swipe = touchpad.Swipe()
        for room, slowest in ((5000, 0), (400, 2500)):
            swipe.last, swipe.speed = 1.0, 4700.0
            swipe.lift(1.01)
            swipe.meet_end(-9000, room)
            for _ in range(12):
                swipe.drift(0.008)
            self.assertEqual(swipe._to_end, room < 850)
            self.assertGreater(swipe.pace(), slowest)
        swipe.stop()

    def test_a_page_that_fits_gives_too(self):
        area, glide = self.scroller(300)
        self.assertEqual(area.verticalScrollBar().maximum(), 0)
        for way in (-1, 1):
            self.moves.clear()
            glide._go(way * (motion.PULL_DEAD + motion.PULL_SOFT), True)
            self.assertAlmostEqual(self.moves[-1], -way * 70 * 0.632, delta=0.5)
            glide._let_go()
            base.spin(0.4)
            self.assertGreater(max(abs(m) for m in self.moves), 48)     # it first gives a little more
            self.assertEqual(self.moves[-1], 0.0)

    def test_the_way_back_is_used_up_before_the_page_moves(self):
        area, glide = self.scroller()
        glide._go(-250.0, True)
        glide._let_go()
        glide._go(20.0, True)
        self.assertEqual(area.verticalScrollBar().value(), 0)
        glide._go(200.0, True)
        self.assertEqual(self.moves[-1], 0.0)
        self.assertGreater(area.verticalScrollBar().value(), 150)

    def test_the_wheel_stops_at_the_end(self):
        _, glide = self.scroller()
        glide.wheel(120)
        base.spin(0.3)
        self.assertEqual(self.moves, [])

    def test_the_edges_on_a_folder(self):
        self.shelf._show_folders()
        base.spin(1.5)
        tile = next(t for t in self.shelf._ordered_tiles if t.stacked)
        tile._hovered = False
        picture = tile.grab().toImage()
        dpr = picture.devicePixelRatio()
        at = lambda x, y: picture.pixelColor(int((x + 0.5) * dpr), int((y + 0.5) * dpr)).name()
        for i, (dark, bright, inset) in enumerate(bookshelf._STACK_EDGES):
            y, x = 8 + 3 * i, 8 + inset
            self.assertEqual([at(80, y), at(x, y + 1), at(x + 1, y + 1), at(167 - inset, y + 1), at(80, y + 2)],
                             [dark, dark, "#ffffff", dark, bright])
        self.assertEqual([at(80, 21), at(9, 21)], ["#ffffff", "#ffffff"])
        self.assertNotEqual(at(8, 21), "#ffffff")

    def test_the_search_box(self):
        rail, shelf = self.w._sidebar, self.shelf
        comic = self.enter()
        folder = shelf._current_folder
        rail._btn_search.click()
        base.spin(0.4)
        box = rail._search_input
        self.assertEqual((box.x(), box.width(), box.height(), box.arrow.width()), (48, 264, 48, 40))
        self.assertTrue(box.isVisible() and rail._search_active)
        QTest.keyClicks(box, "Alpha 1")
        base.spin(0.4)
        self.assertEqual(shelf._search_query, "")           # nothing until Enter
        QTest.keyClick(box, Qt.Key.Key_Escape)
        self.assertFalse(rail.is_open())
        rail._btn_search.click()
        QTest.keyClicks(box, "Alpha 1")
        box.arrow.click()
        base.spin(1.0)
        header = shelf._header
        self.assertFalse(rail.is_open())
        self.assertEqual((rail._active, header._search_box.text()), ("search", "Alpha 1"))
        self.assertTrue(header._search_box.isVisible() and header.has_back)
        self.assertFalse(header._title.isVisible() or header._sort_btn.isVisible() or header._filter_btn.isVisible())
        self.assertIn(comic.id, shelf._comic_tiles)
        header._search_box.setText("zzqx")
        base.spin(0.4)
        self.assertIn(comic.id, shelf._comic_tiles)
        QTest.keyClick(header._search_box, Qt.Key.Key_Return)
        base.spin(1.0)
        self.assertEqual(shelf._ordered_tiles, [])
        shelf._on_back_clicked()
        base.spin(1.0)
        self.assertEqual((shelf._current_folder, shelf._search_query), (folder, ""))
        self.assertTrue(header._title.isVisible() and not header._search_box.isVisible())
        shelf.search("Alpha 1")
        shelf.show_bookmarks()
        base.spin(0.6)
        self.assertEqual((shelf._search_query, header._search_box.isVisible()), ("", False))

    def test_the_bar_while_selecting(self):
        self.enter()
        base.spin(1.0)
        shelf, header = self.shelf, self.shelf._header
        title = header._title.text()
        shown = lambda: [b.toolTip() for b in header.icon_buttons() if b.isVisible()]
        self.assertEqual((header._select_btn.width(), header._options_btn.width()), (68, 48))
        header._select_btn.click()
        base.spin(0.1)
        self.assertEqual(shown(), ["Select all", "Select none", "Selection", "More"])
        self.assertEqual((header._title.text(), header._title.isVisible(), header._sort_btn.isVisible()),
                         (title, True, False))
        header._all_btn.click()
        base.spin(0.1)
        self.assertEqual(shown(), ["Select all", "Select none", "Mark as read", "Mark as unread",
                                   "Favorite", "Hide", "Selection", "More"])
        end = header.width()
        self.assertEqual([end - b.mapTo(header, QPoint(0, 0)).x() for b in header.icon_buttons()],
                         [620, 552, 452, 384, 284, 184, 116, 48])
        ids = set(shelf._selected_ids)
        header._fav_btn.click()
        base.spin(0.3)
        self.assertFalse(shelf._selection_mode)
        self.assertTrue(all(self.w._library.get_comic_by_id(i).favorite for i in ids))
        header._select_btn.click()
        header._all_btn.click()
        header._fav_btn.click()
        base.spin(0.3)
        self.assertFalse(any(self.w._library.get_comic_by_id(i).favorite for i in ids))
        header._select_btn.click()
        header._all_btn.click()
        header._read_btn.click()
        base.spin(0.3)
        self.assertEqual({self.w._library.get_comic_by_id(i).read_status for i in ids}, {"read"})
        for i in ids:
            self.w._library.set_read_status(i, "unread")
