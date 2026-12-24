"""Mouse wheel, touchpad, clicks and zoom on a page, as Windows sends them."""
import time
import unittest
from unittest import mock

import test_tags_and_mcp as base
import motion
import touchpad
import touchpad_fingers
from swipes import SWIPES
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent, QPixmap, QWheelEvent
from viewer import ComicViewer, FitMode

setUpModule = base.setUpModule
NONE = Qt.KeyboardModifier.NoModifier
LEFT = Qt.MouseButton.LeftButton


class PageInput(unittest.TestCase):
    def setUp(self):
        self.v = v = ComicViewer()
        self.addCleanup(v.close)
        v.set_animate(False)
        v.resize(800, 600)
        v.show()
        base.spin(0.1)
        self.turns = []
        v.page_forward.connect(lambda: self.turns.append(1))
        v.page_back.connect(lambda: self.turns.append(-1))
        self.page()

    def page(self, width=1000, height=1500):
        pix = QPixmap(width, height)
        pix.fill(Qt.GlobalColor.red)
        self.v.set_image_pixmap(pix)

    def wheel(self, y, x=0, mods=NONE, at=(400, 300)):
        pos = QPointF(*at)
        self.v.wheelEvent(QWheelEvent(pos, pos, QPoint(), QPoint(x, y), Qt.MouseButton.NoButton,
                                      mods, Qt.ScrollPhase.NoScrollPhase, False))

    def mouse(self, kind, y):
        held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else LEFT
        button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else LEFT
        event = QMouseEvent(kind, QPointF(700, y), QPointF(700, y), button, held, NONE)
        {QEvent.Type.MouseMove: self.v.mouseMoveEvent, QEvent.Type.MouseButtonPress: self.v.mousePressEvent,
         QEvent.Type.MouseButtonDblClick: self.v.mouseDoubleClickEvent,
         QEvent.Type.MouseButtonRelease: self.v.mouseReleaseEvent}[kind](event)

    def test_each_notch_turns_a_page(self):
        for y in (-120, -120, 120):
            self.wheel(y)
            time.sleep(0.2)
        self.assertEqual(self.turns, [1, 1, -1])

    def test_a_touchpad_swipe_turns_one_page_and_the_next_one_too(self):
        for n in range(2):
            self.fingers(x=-170, times=9)
            for x in (-290, -270, -130, -90, -50):      # lifted: Windows sends the rest more slowly
                time.sleep(0.022)
                self.wheel(0, x=x)
            self.assertEqual(self.turns, [1] * n)       # only when it is at rest
            base.spin(0.8)
        self.assertEqual(self.turns, [1, 1])
        self.fingers(x=-14, times=20)           # slow and short: it goes back
        self.assertTrue(self.v._aside.isVisible())
        base.spin(1.0)
        self.assertEqual((self.turns, self.v._aside.isVisible()), ([1, 1], False))
        self.fingers(y=-170, times=9)           # up and down does nothing to a whole page
        base.spin(0.4)
        self.assertEqual(self.turns, [1, 1])

    def fingers(self, x=0, y=0, times=1):
        for _ in range(times):
            self.wheel(y, x=x)
            until = time.perf_counter() + 0.008
            while time.perf_counter() < until:
                base.app.processEvents()

    def test_swipes_go_as_far_as_in_cover(self):
        for name, (sent, cover) in SWIPES.items():
            swipe, place, last = touchpad.Swipe(), 0.0, 0
            for turn in sent.split():
                ms, units = turn.split(":")
                ms = int(ms)
                place += swipe.drift((ms - last) / 1000) if place else 0
                place += swipe.turn(10 + ms / 1000, -int(units))
                last = ms
            place += swipe.drift(5)
            self.assertAlmostEqual(place / cover, 1, delta=0.15, msg=name)

    def test_fingers_laid_down_stop_the_page_and_lifted_let_it_swing(self):
        self.v.set_fit_mode(FitMode.FIT_WIDTH)
        self.page(height=9000)
        bar, real = self.v.verticalScrollBar(), touchpad_fingers.Fingers()
        self.v._glide._real = real
        real.touched.connect(self.v._glide._touched)
        real.lifted.connect(self.v._glide._lifted)
        with mock.patch.object(real, "now", lambda: real.down):
            real.report([(0, True)])
            self.assertFalse(real.down)
            real.report([(1, True)])
            self.fingers(y=-165, times=10)
            before = bar.value()
            real.report([(0, False), (1, False)])
            self.fingers(y=-300, times=5)       # what Windows sends after that does not count
            base.spin(0.2)
            there = bar.value()
            self.assertGreater(there, before + 300)
            real.report([(0, True), (1, True)])
            base.spin(0.3)
            self.assertEqual(bar.value(), there)
            real.report([(0, False), (1, False)])
            self.assertFalse(self.v._glide.fingers.drifts())

    def test_the_page_gives_a_little_at_its_end(self):
        self.v.set_fit_mode(FitMode.FIT_WIDTH)
        self.page()
        self.fingers(y=100, times=25)
        self.assertTrue(20 < self.v._pixmap_item.y() < 60, self.v._pixmap_item.y())
        base.spin(0.6)
        self.assertEqual((self.v._pixmap_item.y(), self.v.verticalScrollBar().value(), self.turns), (0, 0, []))

    def test_a_notch_moves_a_fifth_of_the_page_and_stops_dead_at_the_end(self):
        self.v.set_fit_mode(FitMode.FIT_WIDTH)
        self.page()
        bar = self.v.verticalScrollBar()
        self.assertEqual((bar.value(), bar.maximum()), (0, 600))
        self.wheel(-120)
        base.spin(0.35)
        self.assertEqual(bar.value(), 120)
        self.wheel(-120)                # notches add up while the page still moves
        self.wheel(-120)
        base.spin(0.35)
        self.assertEqual(bar.value(), 360)
        base.spin(0.2)
        self.fingers(y=40, times=30)    # a touchpad: many small turns, moved at once and far less
        self.assertAlmostEqual(bar.value(), 360 - 29 * 40 * touchpad.PX, delta=12)
        base.spin(0.5)
        for _ in range(5):
            self.wheel(-120)
        base.spin(0.35)
        self.assertEqual((bar.value(), self.turns), (600, []))

    def test_going_back_shows_the_end_of_a_tall_page(self):
        self.v.set_fit_mode(FitMode.FIT_WIDTH)
        self.v.page_back.connect(self.page)
        self.v.turn(-1, at_end=True)
        bar = self.v.verticalScrollBar()
        self.assertEqual((bar.value(), bar.maximum()), (600, 600))

    def test_zoom_starts_from_what_is_shown_and_keeps_its_place(self):
        v, before = self.v, self.v._shown_scale()
        self.assertAlmostEqual(before, 0.4, 2)
        self.wheel(120, mods=Qt.KeyboardModifier.ControlModifier)
        base.spin(0.4)
        self.assertAlmostEqual(v._shown_scale(), before * 1.1, 2)
        for _ in range(12):
            self.wheel(120, mods=Qt.KeyboardModifier.ControlModifier)
        base.spin(0.4)
        spot = v.mapToScene(300, 200)
        part = spot.x() / v.sceneRect().width(), spot.y() / v.sceneRect().height()
        self.wheel(120, mods=Qt.KeyboardModifier.ControlModifier, at=(300, 200))
        base.spin(0.4)
        spot = v.mapToScene(300, 200)
        now = spot.x() / v.sceneRect().width(), spot.y() / v.sceneRect().height()
        self.assertAlmostEqual(part[0], now[0], 2)
        self.assertAlmostEqual(part[1], now[1], 2)
        self.assertEqual(v.base_fit, FitMode.FIT_PAGE)
        for _ in range(20):
            self.wheel(-120, mods=Qt.KeyboardModifier.ControlModifier)
        base.spin(0.4)
        self.assertEqual(v.fit_mode, FitMode.FIT_PAGE)
        self.assertEqual(self.turns, [])

    def test_a_new_page_is_shown_whole(self):
        self.v.zoom_in()
        base.spin(0.4)
        self.page()
        self.assertEqual(self.v.fit_mode, FitMode.FIT_PAGE)

    def test_drag_moves_a_zoomed_page_and_does_not_turn_it(self):
        for _ in range(8):
            self.v.zoom_in()
        base.spin(0.4)
        bar = self.v.verticalScrollBar()
        start = bar.value()
        self.mouse(QEvent.Type.MouseButtonPress, 300)
        for y in (280, 250, 200):
            self.mouse(QEvent.Type.MouseMove, y)
        self.mouse(QEvent.Type.MouseButtonRelease, 200)
        self.assertAlmostEqual(bar.value(), start + 100, delta=2)
        self.assertEqual(self.turns, [])

    def test_a_click_shows_the_rest_of_a_tall_page_first(self):
        self.v.set_fit_mode(FitMode.FIT_WIDTH)
        self.page()                         # 600 hidden: three steps of 200
        seen = []
        for _ in range(4):
            self.mouse(QEvent.Type.MouseButtonPress, 300)
            self.mouse(QEvent.Type.MouseButtonRelease, 300)
            base.spin(0.6)
            seen.append((self.v.verticalScrollBar().value(), len(self.turns)))
        self.assertEqual(seen, [(200, 0), (400, 0), (600, 0), (600, 1)])

    def test_fast_clicks_each_turn_a_page(self):
        for _ in range(2):              # Windows calls every second press a double click
            self.mouse(QEvent.Type.MouseButtonPress, 300)
            self.mouse(QEvent.Type.MouseButtonRelease, 300)
            self.mouse(QEvent.Type.MouseButtonDblClick, 300)
            self.mouse(QEvent.Type.MouseButtonRelease, 300)
        self.assertEqual(self.turns, [1, 1, 1, 1])


if __name__ == "__main__":
    unittest.main()
