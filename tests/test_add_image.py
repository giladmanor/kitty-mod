"""Pictures dropped on the wallpaper picker: what is taken, what is refused."""
import importlib.util
import os
import shutil
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location('add_image', os.path.join(ROOT, 'scripts', 'add_image.py'))
add = importlib.util.module_from_spec(spec)
spec.loader.exec_module(add)

JPEG = b'\xff\xd8\xff\xe0 one'
OTHER = b'\xff\xd8\xff\xe0 two'


class AddImage(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_same_picture_once_and_another_of_its_name_kept_apart(self):
        first = add.save(self.folder, JPEG, '/x/my photo.png')
        self.assertEqual(os.path.basename(first), 'my-photo.jpg')  # named for what it is
        self.assertEqual(add.save(self.folder, JPEG, 'my photo.jpg'), first)
        self.assertNotEqual(add.save(self.folder, OTHER, 'my photo.jpg'), first)
        self.assertEqual(len(os.listdir(self.folder)), 2)

    def test_not_a_picture(self):
        with self.assertRaises(add.Refused):
            add.save(self.folder, b'<svg/>', 'a.jpg')

    def test_only_the_public_web(self):
        for url in ('http://127.0.0.1/a.jpg', 'http://192.168.1.1/a.jpg', 'http://[::1]/a.jpg', 'ftp://example.com/a'):
            with self.subTest(url=url), self.assertRaises(add.Refused):
                add.public(url)

    def test_a_pin_page_gives_its_picture(self):
        pages = {
            'https://www.pinterest.com/pin/1/':
                b'<meta property="og:image" content="https://i.pinimg.com/736x/ab/cd.jpg"/>',
            'https://i.pinimg.com/originals/ab/cd.jpg': JPEG,
        }
        with mock.patch.object(add, 'download', lambda url: pages[url]):
            self.assertEqual(add.picture('https://www.pinterest.com/pin/1/'),
                             (JPEG, 'https://i.pinimg.com/originals/ab/cd.jpg'))


if __name__ == '__main__':
    unittest.main()
