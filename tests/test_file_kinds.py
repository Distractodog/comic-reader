"""Archives whose name does not match what they are. Run: python -m unittest discover tests"""
import tempfile
import unittest
import zipfile
from pathlib import Path

import test_tags_and_mcp as base  # noqa: F401  sets DOKUSHA_DATA before anything else
import py7zr
from archive_handler import CB7Reader, CBZReader, open_comic
from comicinfo import parse_comicinfo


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


if __name__ == "__main__":
    unittest.main()
