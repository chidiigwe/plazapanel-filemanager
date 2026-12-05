import os
import tempfile
import unittest

from safe_downloads import read_download
from safe_mutations import FileError


class DownloadTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name

        with open(
            os.path.join(self.root, "example.txt"), "wb"
        ) as f:
            f.write(b"PlazaPanel download test")

    def tearDown(self):
        self.temp.cleanup()

    def test_download_file(self):
        result = read_download(self.root, "example.txt")
        self.assertEqual(
            result,
            b"PlazaPanel download test"
        )

    def test_reject_traversal(self):
        with self.assertRaises(FileError):
            read_download(self.root, "../etc/passwd")

    def test_reject_symlink(self):
        os.symlink(
            "example.txt",
            os.path.join(self.root, "linked.txt")
        )

        with self.assertRaises(OSError):
            read_download(self.root, "linked.txt")

    def test_reject_directory(self):
        os.mkdir(os.path.join(self.root, "folder"))

        with self.assertRaises((FileError, OSError)):
            read_download(self.root, "folder")

    def test_reject_hardlink(self):
        os.link(
            os.path.join(self.root, "example.txt"),
            os.path.join(self.root, "linked-copy.txt")
        )

        with self.assertRaises(FileError):
            read_download(self.root, "linked-copy.txt")


if __name__ == "__main__":
    unittest.main(verbosity=2)
