import os
import tempfile
import unittest
import zipfile

from safe_archives import create_folder_zip
from safe_mutations import FileError


class FolderZipTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name

        os.mkdir(os.path.join(self.root, "website"))
        os.mkdir(os.path.join(self.root, "website", "assets"))

        with open(
            os.path.join(self.root, "website", "index.html"), "wb"
        ) as f:
            f.write(b"<h1>PlazaPanel</h1>")

        with open(
            os.path.join(self.root, "website", "assets", "style.css"), "wb"
        ) as f:
            f.write(b"body { color: black; }")

    def tearDown(self):
        self.temp.cleanup()

    def test_folder_zip(self):
        create_folder_zip(self.root, "website", "website.zip")

        with zipfile.ZipFile(
            os.path.join(self.root, "website.zip")
        ) as archive:
            self.assertEqual(
                archive.read("website/index.html"),
                b"<h1>PlazaPanel</h1>"
            )
            self.assertIn(
                "website/assets/style.css",
                archive.namelist()
            )

    def test_no_overwrite(self):
        create_folder_zip(self.root, "website", "website.zip")

        with self.assertRaises(FileError):
            create_folder_zip(self.root, "website", "website.zip")

    def test_reject_symlink(self):
        os.symlink(
            "index.html",
            os.path.join(self.root, "website", "linked.html")
        )

        with self.assertRaises(OSError):
            create_folder_zip(self.root, "website", "archive.zip")

        self.assertFalse(
            os.path.exists(os.path.join(self.root, "archive.zip"))
        )

    def test_reject_zip_inside_source(self):
        with self.assertRaises(FileError):
            create_folder_zip(
                self.root, "website", "website/archive.zip"
            )

    def test_reject_traversal(self):
        with self.assertRaises(FileError):
            create_folder_zip(
                self.root, "../website", "archive.zip"
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
