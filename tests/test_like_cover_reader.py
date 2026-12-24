"""The reader's side of what was measured from Cover. Run: python -m unittest discover tests"""
import time
import unittest

import test_like_cover as like
import test_tags_and_mcp as base

setUpModule = base.setUpModule


class LikeCoverReader(like.Window):
    def test_a_comic_opens_and_closes_through_black(self):
        w, change = self.w, self.w._page_change
        comic = self.enter()
        base.spin(1.0)

        def watch(act, seconds):
            seen, began = [], time.perf_counter()
            act()
            while time.perf_counter() - began < seconds:
                base.spin(0.005)
                seen.append((round((time.perf_counter() - change._began) * 1000), not change.isHidden() and change._now))
            return lambda ms: next(s for at, s in seen if at >= ms)

        at = watch(lambda: w._open_comic_from_bookshelf(comic.file_path), 1.1)
        self.assertEqual([at(t)[0] for t in (80, 240, 400, 540)], ["old", "ground", "black", "new"])
        self.assertAlmostEqual(at(540)[1], 0.1)
        self.assertAlmostEqual(at(720)[1], 0.55, delta=0.1)
        self.assertFalse(at(960))
        self.assertTrue(w._is_reading_view())
        at = watch(w._back_to_library, 0.5)
        self.assertEqual([at(t)[0] for t in (80, 220)], ["old", "black"])
        self.assertFalse(at(350))
        base.spin(0.8)
        self.assertEqual(self.shelf._grid_widget.y(), 0)
        self.assertFalse(w._is_reading_view())

    def test_leaving_a_comic_that_still_opens_shows_no_flash(self):
        w, change = self.w, self.w._page_change
        comic = self.enter()
        base.spin(1.0)
        w._open_comic_from_bookshelf(comic.file_path)
        base.spin(0.25)
        self.assertTrue(w._is_reading_view())
        spots = [(x, y) for x in range(100, change.width(), 97) for y in range(60, change.height(), 61)]
        look = lambda image: [image.pixelColor(*spot).getRgb() for spot in spots]
        seen = look(change.grab().toImage())
        w._back_to_library()
        self.assertEqual((change._now[0], look(change._old.toImage())), ("old", seen))

    def test_the_bars_move_like_covers(self):
        w = self.w
        w._open_comic_from_bookshelf(self.enter().file_path)
        base.spin(1.2)
        self.assertEqual(w._bars, (0, 0, 0))
        w._on_escape()
        w._bars_anim.pause()
        for ms, dim, slid in ((55, 0.37, 0.0), (140, 0.93, 0.875), (225, 1.0, 1.0)):
            w._on_bars_frame(ms)
            self.assertAlmostEqual(w._bars[0], dim, 2)
            self.assertAlmostEqual(w._bars[2], slid, 2)
        w._bars_anim.resume()
        base.spin(0.4)
        self.assertEqual((w._bars, w._reader_bar.y()), ((1, 1, 1), 0))
        w._on_escape()
        w._bars_anim.pause()
        w._on_bars_frame(35)
        self.assertAlmostEqual(w._bars[2], 0.5, 2)
        w._on_bars_frame(150)
        self.assertEqual((round(w._bars[0], 2), w._bars[2]), (0.5, 0))
        w._bars_anim.resume()
        base.spin(0.5)
        self.assertTrue(w._reader_bar.isHidden() and w._sidebar.isHidden() and w._is_reading_view())

    def test_the_bars_come_in_past_the_last_page(self):
        w = self.w
        w._open_comic_from_bookshelf(self.enter().file_path)
        base.spin(1.0)
        path = w._reader.file_path
        w.last_page()
        base.spin(0.3)
        w.next_page()
        base.spin(0.4)
        self.assertFalse(w._chrome_hidden)
        self.assertEqual(w._reader.file_path, path)

    def test_page_up_shows_the_end_of_the_page_before(self):
        from viewer import FitMode
        w = self.w
        w._open_comic_from_bookshelf(self.enter().file_path)
        base.spin(1.0)
        w._set_page_mode("single")
        w._set_fit_mode(FitMode.FIT_WIDTH)
        w.first_page()
        base.spin(0.3)
        bar = w.viewer.verticalScrollBar()
        w._whole_page(1)
        base.spin(0.3)
        self.assertEqual((w._current_page, bar.value()), (1, 0))
        w._whole_page(-1)
        base.spin(0.3)
        self.assertEqual((w._current_page, bar.value()), (0, bar.maximum()))
        self.assertGreater(bar.maximum(), 0)

    def test_two_pages_with_and_without_a_cover(self):
        import prefs
        w = self.w
        w._open_comic_from_bookshelf(self.enter().file_path)
        base.spin(1.0)
        w._cache.wide.clear()
        w._set_page_mode("double")
        self.assertEqual([w._spread_start(p) for p in range(5)], [0, 0, 2, 2, 4])
        w._set_page_mode("cover")
        self.assertEqual([w._spread_start(p) for p in range(5)], [0, 1, 1, 3, 3])
        self.assertTrue(prefs.get_bool(prefs.COVER_ALONE))

    def test_image_settings(self):
        import prefs
        w = self.w
        w._open_comic_from_bookshelf(self.enter().file_path)
        base.spin(1.0)
        w._show_image_settings()
        panel = w._image_panel
        self.assertTrue(w._page_tint.isHidden())
        panel.brightness.setValue(10)
        panel.choices["balanced"].setChecked(True)
        self.assertEqual((w._page_tint.isHidden(), w._page_tint._level, w.viewer._quality), (False, 0.5, "balanced"))
        panel.brightness.setValue(20)
        panel.choices["best"].setChecked(True)
        self.assertTrue(w._page_tint.isHidden())
        panel.close()
        w._back_to_library()
        base.spin(0.3)
        self.assertEqual(prefs.get_str(prefs.IMAGE_QUALITY), "best")


if __name__ == "__main__":
    unittest.main()
