"""The settings page, its controls, and the quiet refresh. Run: python -m unittest discover tests"""
import unittest
from pathlib import Path
from unittest import mock

import test_tags_and_mcp as base
import controls
import prefs
import settings_view
from library_scanner import LibraryRefresher
from main_window import MainWindow
from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

setUpModule = base.setUpModule
LEFT = Qt.MouseButton.LeftButton


class Page(unittest.TestCase):
    def setUp(self):
        self.w = w = MainWindow()
        self.addCleanup(w.close)
        w.resize(1200, 700)
        w.show()
        base.spin(0.5)
        w._open_settings()
        base.spin(0.8)

    def control(self, kind, words):
        """The control under the label with these words."""
        from PyQt6.QtWidgets import QLabel
        page = self.w._settings_view
        label = next(x for x in page.findChildren(QLabel) if x.text() == words)
        spot = label.mapTo(page, QPoint(0, 0)).y()
        return min((c for c in label.parentWidget().findChildren(kind) if c.mapTo(page, QPoint(0, 0)).y() > spot),
                   key=lambda c: c.mapTo(page, QPoint(0, 0)).y())

    def test_every_part_opens(self):
        page = self.w._settings_view
        for i in range(len(settings_view.SECTIONS)):
            page._go_to_section(i)
            base.spin(0.7)
            self.assertFalse(page.grab().isNull())
        self.w._close_settings()
        self.assertFalse(page.isVisible())

    def test_switch_and_dropdown_are_kept_and_used(self):
        w = self.w
        folders = self.control(controls.Switch, "Display folders before files")
        self.assertFalse(folders.isChecked())
        folders.click()
        self.assertTrue(prefs.get_bool(prefs.FOLDERS_FIRST))
        folders.click()
        ground = self.control(controls.Choice, "Change page background color")
        ground.choose("white" if any(v == "white" for _, v in ground.items()) else ground.items()[1][1])
        self.addCleanup(ground.choose, ground.items()[0][1])
        self.assertEqual(w.viewer.backgroundBrush().color().name(), "#ffffff")

    def test_the_list_opens_over_the_field_and_chooses(self):
        field = self.control(controls.Choice, "Change page background color")
        before = field.value()
        QTest.mouseClick(field, LEFT)
        base.spin(0.4)
        popup = QApplication.activePopupWidget()
        self.assertIsInstance(popup, controls.ChoiceList)
        other = 1 - popup._at
        QTest.mouseClick(popup, LEFT, pos=QPoint(40, popup.PAD + other * popup.ROW + 10))
        base.spin(0.2)
        self.assertNotEqual(field.value(), before)
        field.choose(before)


class Closing(unittest.TestCase):
    def test_no_refresh_once_the_library_is_closed(self):
        """Windows can call the window active once more while it is being closed. An
        error in the refresh, for want of a library, would be a crash."""
        w = MainWindow()
        w.show()
        base.spin(0.3)
        w._refresher.last = -1000       # it is a while since the last look
        prefs.set_value(prefs.AUTO_REFRESH, True)
        self.addCleanup(prefs.set_value, prefs.AUTO_REFRESH, False)
        with mock.patch.object(w, "isActiveWindow", return_value=True), mock.patch.object(w._refresher, "start") as start:
            w.close()
            start.reset_mock()
            QApplication.sendEvent(w, QEvent(QEvent.Type.ActivationChange))
        start.assert_not_called()


class Refresh(base.Base):
    def refresh(self):
        worker = LibraryRefresher(self.lib)
        told = []
        worker.changed.connect(lambda: told.append(1))
        worker.run()
        return told

    def test_new_gone_and_back(self):
        new = base.COMICS / "Alpha" / "Alpha 3.cbz"
        old = base.COMICS / "Gamma" / "Gamma.cbz"
        away = old.with_suffix(".away")
        self.addCleanup(new.unlink, missing_ok=True)
        self.assertFalse(self.refresh())
        new.write_bytes((base.COMICS / "Alpha" / "Alpha 1.cbz").read_bytes())
        self.assertTrue(self.refresh())
        names = lambda: {Path(c.file_path).name for c in self.lib.get_all_comics()}
        self.assertIn("Alpha 3.cbz", names())
        old.rename(away)
        try:
            self.assertTrue(self.refresh())
            shown = {f.name for f in self.lib.get_subfolders(None)}
            self.assertEqual(shown, {"Alpha", "Beta"})
            self.assertIn("Gamma.cbz", names())         # its tags and place stay
        finally:
            away.rename(old)
        self.assertTrue(self.refresh())
        self.assertIn("Gamma", {f.name for f in self.lib.get_subfolders(None)})
        extra = next(c.id for c in self.lib.get_all_comics() if c.file_path == str(new))
        self.lib.remove_comic(extra)

    def test_a_folder_that_is_not_there_hides_nothing(self):
        away = base.COMICS.with_name("Unplugged")
        base.COMICS.rename(away)
        try:
            self.refresh()
            self.assertEqual(self.lib.gone, set())
        finally:
            away.rename(base.COMICS)


class Borders(unittest.TestCase):
    def test_empty_edges_are_cut(self):
        import preloader
        page = QImage(400, 600, QImage.Format.Format_RGB32)
        page.fill(QColor("white"))
        blank = page.copy()
        painter = QPainter(page)
        painter.fillRect(100, 150, 200, 300, QColor("#335577"))
        painter.end()
        cut = preloader.trim_borders(page)
        self.assertTrue(200 <= cut.width() < 230 and 300 <= cut.height() < 340, cut.size())
        self.assertEqual(preloader.trim_borders(blank).size(), blank.size())


if __name__ == "__main__":
    unittest.main()
