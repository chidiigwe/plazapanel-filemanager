import os
import tempfile
import unittest
import zipfile

from safe_mutations import FileError
from safe_archives import create_zip


class ArchiveTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name

        with open(
            os.path.join(self.root, "sample.txt"), "wb"
        ) as f:
            f.write(b"PlazaPanel archive test")

    def tearDown(self):
        self.temp.cleanup()

    def test_create_zip(self):
        create_zip(
            self.root,
            ["sample.txt"],
            "backup.zip"
        )

        with zipfile.ZipFile(
            os.path.join(self.root, "backup.zip")
        ) as archive:
            self.assertEqual(
                archive.read("sample.txt"),
                b"PlazaPanel archive test"
            )

    def test_reject_traversal(self):
        with self.assertRaises(FileError):
            create_zip(
                self.root,
                ["../outside.txt"],
                "backup.zip"
            )

    def test_reject_symlink(self):
        os.symlink(
            "sample.txt",
            os.path.join(self.root, "linked.txt")
        )

        with self.assertRaises(OSError):
            create_zip(
                self.root,
                ["linked.txt"],
                "backup.zip"
            )

    def test_no_overwrite(self):
        create_zip(
            self.root,
            ["sample.txt"],
            "backup.zip"
        )

        with self.assertRaises(FileError):
            create_zip(
                self.root,
                ["sample.txt"],
                "backup.zip"
            )

    def test_reject_destination_traversal(self):
        with self.assertRaises(FileError):
            create_zip(
                self.root,
                ["sample.txt"],
                "../backup.zip"
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
