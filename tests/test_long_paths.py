"""Comics whose path is longer than Windows normally allows are found, opened and kept."""
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from archive_handler import open_comic
from library import Library
from library_scanner import LibraryScanner
from long_paths import on_disk, shown


class LongPaths(unittest.TestCase):
    def test_found_opened_and_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "comics"
            folder = root / ("a" * 90) / ("b" * 90)
            os.makedirs(on_disk(folder, always=True))
            comic = folder / ("c" * 90 + ".cbz")
            with zipfile.ZipFile(on_disk(comic), "w") as z:
                z.writestr("1.png", b"page")
            library = Library(Path(tmp) / "library.db")
            results = []
            for _ in range(2):          # the second scan must not take it for a lost file
                scanner = LibraryScanner(library, root)
                scanner.finished.connect(results.append)
                scanner.run()
            self.assertEqual([r.added for r in results], [1, 0], [r.errors for r in results])
            self.assertTrue(library.comic_exists(str(comic)))
            with open_comic(str(comic)) as reader:
                self.assertEqual(reader.get_page_bytes(0), b"page")
            renamed = folder / ("c" * 85 + " new.cbz")
            os.rename(on_disk(comic), on_disk(renamed))
            self.assertEqual(library.follow_renamed_files(), 1)
            self.assertTrue(library.comic_exists(str(renamed)))
            library._conn.close()
            # Python's Windows rmtree cannot reliably remove children beyond MAX_PATH.
            if os.name == "nt":
                shutil.rmtree(on_disk(root, always=True))

    @unittest.skipUnless(os.name == "nt", "Windows paths")
    def test_there_and_back(self):
        for path in ("C:\\" + "x" * 300, "\\\\server\\share\\" + "x" * 300):
            self.assertTrue(on_disk(path).startswith("\\\\?\\"))
            self.assertEqual(shown(on_disk(path)), path)
        self.assertEqual(on_disk("C:\\short.cbz"), "C:\\short.cbz")


if __name__ == "__main__":
    unittest.main()
