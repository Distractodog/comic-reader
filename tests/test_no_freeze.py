"""Pages decode in the background while the window draws, without locking each other."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CODE = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
from PyQt6.QtCore import QBuffer, QIODevice, QThread
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import QApplication, QLabel
from preloader import decode
app = QApplication([])
noise = QImage(os.urandom(60000), 100, 150, QImage.Format.Format_RGB32).scaled(800, 1200)
buffer = QBuffer(); buffer.open(QIODevice.OpenModeFlag.WriteOnly); noise.save(buffer, "JPG")
data = bytes(buffer.data()); stop = []; made = []
class Loader(QThread):
    def run(self):
        while not stop:
            made.append(decode(data).width())
loaders = [Loader(), Loader()]
[one.start() for one in loaders]
noise.scaled(24, 24).save(sys.argv[2])
label = QLabel("x"); label.resize(1200, 800); label.show()
end = time.time() + 4
while time.time() < end:
    QPixmap(sys.argv[2]); label.grab(); app.processEvents(); QImage.fromData(data)
stop.append(1); [one.wait() for one in loaders]
assert len(made) > 20 and set(made) == {800}, len(made)
print("fine", flush=True); os._exit(0)
"""


class NoFreeze(unittest.TestCase):
    def test_background_pages_never_lock_the_window(self):
        src = str(Path(__file__).resolve().parent.parent / "src")
        picture = os.path.join(tempfile.mkdtemp(), "small.png")
        done = subprocess.run([sys.executable, "-c", CODE, src, picture], capture_output=True, text=True,
                              timeout=40, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        self.assertIn("fine", done.stdout, done.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
