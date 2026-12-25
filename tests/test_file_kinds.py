"""Archives whose name does not match what they are. Run: python -m unittest discover tests"""
import tempfile
import unittest
import zipfile
from pathlib import Path

import test_tags_and_mcp as base  # noqa: F401  sets DOKUSHA_DATA before anything else
import py7zr
from archive_handler import CB7Reader, CBZReader, open_comic
from comicinfo import parse_comicinfo
from library import Library, comic_name, compute_content_signature
from library_scanner import LibraryScanner
from PyQt6.QtGui import QImage


class Kinds(unittest.TestCase):
    def test_wrong_suffix(self):
        with tempfile.TemporaryDirectory() as home:
            zipped, seven = Path(home, "日本 [x].cbr"), Path(home, "b.cbr")
            with zipfile.ZipFile(zipped, "w") as z:
                z.writestr("1.jpg", b"one")
                z.writestr("ComicInfo.xml", "<ComicInfo><Title>Rain</Title></ComicInfo>")
            page = Path(home, "1.jpg")
            page.write_bytes(b"two")
            with py7zr.SevenZipFile(seven, "w") as z:
                z.write(page, "1.jpg")
            for path, kind, data in ((zipped, CBZReader, b"one"), (seven, CB7Reader, b"two")):
                with open_comic(str(path)) as reader:
                    self.assertIsInstance(reader, kind)
                    self.assertEqual(reader.get_page_bytes(0), data)
            self.assertEqual(parse_comicinfo(str(zipped))["title"], "Rain")

    def test_folders_of_pictures_are_comics(self):
        with tempfile.TemporaryDirectory() as home:
            home = Path(home).resolve()

            def put(folder, *files):
                Path(home, folder).mkdir(parents=True, exist_ok=True)
                for f in files:
                    if f.endswith(".png"):
                        QImage(8, 12, QImage.Format.Format_RGB32).save(str(Path(home, folder, f)))
                    else:
                        with zipfile.ZipFile(Path(home, folder, f), "w") as z:
                            z.write(home / "a.png", "1.png")

            put(".", "a.png", "b.png", "c.png")                     # the library folder itself: no comic
            put("Loose/Vol. 2", "1.png", "2.png", "10.png", "._1.png")
            put("Loose/Vol. 3", "1.png", "2.png", "3.png", "4.png")
            put("Series", "x.cbz", "1.png", "2.png", "3.png")       # cover art beside a comic
            put("Above", "1.png", "2.png", "3.png")                 # and above one
            put("Above/In", "y.cbz")
            put("Few", "1.png", "2.png")
            put("__MACOSX/z", "1.png", "2.png", "3.png")
            lib = Library(home / "test.db")

            def scan():
                LibraryScanner(lib, folder=home).run()
                return {Path(c.file_path).relative_to(home).as_posix(): c for c in lib.get_all_comics()}

            found = scan()
            self.assertEqual(set(found), {"Loose/Vol. 2", "Loose/Vol. 3", "Series/x.cbz", "Above/In/y.cbz"})
            loose = found["Loose/Vol. 2"]
            self.assertEqual((loose.page_count, comic_name(loose), Path(loose.cover_path).is_file()), (3, "Vol. 2", True))
            self.assertGreater(loose.file_size, 0)
            with open_comic(loose.file_path) as reader:
                self.assertEqual(reader.pages, ["1.png", "2.png", "10.png"])
            self.assertNotEqual(compute_content_signature(loose.file_path), compute_content_signature(found["Loose/Vol. 3"].file_path))
            lib.set_favorites([loose.id], True)
            Path(loose.file_path).rename(home / "Loose" / "Volume 2")
            self.assertEqual(lib.follow_renamed_files(), 1)
            found = scan()
            self.assertEqual((len(found), found["Loose/Volume 2"].id, found["Loose/Volume 2"].favorite), (4, loose.id, True))
            lib.close()


if __name__ == "__main__":
    unittest.main()
