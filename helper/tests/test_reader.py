import hashlib
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile

from PIL import Image

from comichelper import reader


def picture(size=(60, 90), mode='RGB', color='red', kind='PNG'):
    file = io.BytesIO()
    Image.new(mode, size, color).save(file, kind)
    return file.getvalue()


def line(x, y, text, sure=.99, w=100, h=20):
    return x, y, x + w, y + h, text, sure


class ReaderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        temp = self.root / 'temp'
        temp.mkdir()
        for change in (mock.patch.object(tempfile, 'tempdir', str(temp)), mock.patch.object(reader, 'LIB', self.root / 'lib'),
                       mock.patch.object(reader, 'MODELS', self.root / 'models')):
            change.start()
            self.addCleanup(change.stop)
        self.temp = temp

    def zip(self, name, files):
        with zipfile.ZipFile(self.root / name, 'w') as z:
            for inside, data in files.items():
                z.writestr(inside, data)
        return self.root / name

    def fails(self, path, words):
        with self.assertRaisesRegex(ValueError, words):
            list(reader.pages(path))
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_zip_pages(self):
        path = self.zip('really a zip é.cbr', {
            'p/10.png': picture((10, 20)), 'p/2.PNG': b'damaged', 'p/1.jpg': picture((30, 40), kind='JPEG'), '../../3.png': picture((50, 60)),
            '__MACOSX/p/._1.jpg': b'x', 'p/.hidden.png': b'x', 'ComicInfo.xml': b'x'})
        self.assertEqual([(n, i.size, i.mode) for n, i in reader.pages(path)], [(1, (50, 60), 'RGB'), (2, (30, 40), 'RGB'), (4, (10, 20), 'RGB')])

    def test_tar_pages_and_cleaning_up(self):
        path = self.root / 'b é.cbt'
        with tarfile.open(path, 'w') as t:
            for name in ('2.png', '10.png', '1.png', '../out.png'):
                info = tarfile.TarInfo(name)
                info.size = len(picture())
                t.addfile(info, io.BytesIO(picture()))
            link = tarfile.TarInfo('link.png')
            link.type, link.linkname = tarfile.SYMTYPE, '/etc/hosts'
            t.addfile(link)
        self.assertEqual([n for n, _ in reader.pages(path)], [1, 2, 3])
        self.assertFalse((self.temp / 'out.png').exists())
        some = reader.pages(path)
        next(some)
        some.close()                    # stopped half way
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_folder(self):
        for name in ('10.png', '9.png', 'notes.txt'):
            (self.root / name).write_bytes(picture((int(name[:-4]) if name[0] in '19' else 1, 5)))
        self.assertEqual([i.size[0] for _, i in reader.pages(self.root)], [9, 10])

    def test_what_cannot_be_opened(self):
        (self.root / 'a.pdf').write_bytes(b'%PDF-1.7')
        (self.root / 'broken.cbz').write_bytes(b'nope')
        self.fails(self.root / 'a.pdf', 'PDF')
        self.fails(self.root / 'gone.cbz', 'damaged')
        self.fails(self.root / 'broken.cbz', 'No pages|damaged')
        self.fails(self.zip('empty.cbz', {'a.txt': b'x'}), 'No pages')
        self.fails(self.zip('bad.cbz', {'1.png': b'x'}), 'None of its pages')
        path = self.zip('locked.cbz', {'1.png': picture()})
        data = path.read_bytes()
        at = data.rindex(b'PK\x01\x02') + 8
        path.write_bytes(data[:at] + b'\x01' + data[at + 1:])
        self.fails(path, 'password')
        with mock.patch.object(reader.subprocess, 'run', return_value=mock.Mock(returncode=1, stderr=b'Encrypted file is unsupported')):
            self.fails(self.root / 'broken.cbz', 'password')

    def test_online_only_is_not_opened(self):
        path = mock.Mock(is_dir=lambda: False, stat=lambda: mock.Mock(st_file_attributes=0x400000))
        with self.assertRaisesRegex(ValueError, 'OneDrive'):
            reader._files(path, '')

    def test_huge_and_clear_pictures(self):
        for size, wanted in (((3200, 4800), (1600, 2400)), ((6400, 4800), (3200, 2400)), ((800, 9000), (800, 9000))):
            self.assertEqual(reader._picture(io.BytesIO(picture(size, kind='JPEG'))).size, wanted)
        self.assertEqual(reader._picture(io.BytesIO(picture(mode='RGBA', color=(0, 0, 0, 0)))).getpixel((5, 5)), (255, 255, 255))

    def test_tall_pages_are_cut_between_text(self):
        page = Image.new('RGB', (200, 2000), 'white')
        for y in range(0, 2000, 100):                       # drawn everywhere except the last 40 rows of each hundred
            page.paste(Image.effect_noise((200, 60), 90), (0, y))
        strips = reader._strips(page)
        self.assertEqual(sum(s.height for _, s in strips), 2000)
        self.assertTrue(all(s.height <= 500 for _, s in strips))
        self.assertTrue(all(top % 100 >= 60 for top, _ in strips[1:]), [t for t, _ in strips])

    def test_bubbles(self):
        found = reader._bubbles([
            line(0, 24, 'TAINING, YOU'), line(0, 0, 'ENTER-'), line(0, 48, 'KNOW 100%'),      # one bubble
            line(110, 0, 'NEXT ONE'),                                                         # close, but another bubble
            line(0, 300, '83'), line(300, 300, 'K'), line(300, 400, 'SFF', .7), line(300, 500, 'NO!')])
        self.assertEqual(sorted(b[4] for b in found), ['ENTERTAINING, YOU KNOW 100%', 'NEXT ONE', 'NO!'])

    def test_order(self):
        boxes = [(600, 0, 700, 100, '1'), (100, 50, 200, 150, '2'),             # top row, right one first
                 (600, 300, 700, 380, '3'), (600, 420, 700, 500, '4'),          # two on the right, then two on the left
                 (100, 280, 200, 390, '5'), (100, 400, 200, 520, '6')]
        self.assertEqual(''.join(b[4] for b in reader._order(boxes[::-1], 40)), '123456')
        self.assertEqual(''.join(b[4] for b in reader._order(boxes[:2], 40, manga=False)), '21')

    def test_not_set_up(self):
        self.assertEqual(reader.ready()['text'], False)
        self.assertEqual(len(reader.ready()['missing']), 2)
        for tool in (reader.Reader, reader.Pictures):
            with self.assertRaisesRegex(ValueError, 'Run Setup again'):
                tool()

    def test_download_carries_on_and_checks(self):
        data = b'0123456789'
        asked = []

        def answer(request, timeout):
            asked.append(request.get_header('Range'))
            start = int(asked[-1][6:-1]) if asked[-1] else 0
            body = io.BytesIO(data[start:])
            body.status = 206 if start else 200
            return body
        reader.MODELS.mkdir()
        (reader.MODELS / 'm.part').write_bytes(data[:4])
        with mock.patch.object(reader.urllib.request, 'urlopen', answer):
            reader._download('m', 'http://x/m', 10, hashlib.sha256(data).hexdigest())
            self.assertEqual((reader.MODELS / 'm').read_bytes(), data)
            with self.assertRaisesRegex(OSError, 'damaged'):
                reader._download('n', 'http://x/n', 10, 'wrong')
        self.assertEqual(asked, ['bytes=4-', None])
        self.assertEqual([p.name for p in reader.MODELS.iterdir()], ['m'])

    def test_setup_never_raises(self):
        with mock.patch.object(reader, '_install', side_effect=OSError('no internet')), mock.patch.object(reader.time, 'sleep'), mock.patch('builtins.print') as said:
            self.assertFalse(reader.setup())
        self.assertIn('not set up yet: no internet', said.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
