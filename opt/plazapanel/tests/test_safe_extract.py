import os
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from safe_mutations import FileError
from safe_extract import extract_zip


class ExtractionTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name

    def tearDown(self):
        self.temp.cleanup()

    def make_zip(self, filename, entries):
        with zipfile.ZipFile(
            os.path.join(self.root, filename), "w"
        ) as archive:
            for name, content in entries:
                archive.writestr(name, content)

    def test_extract_file(self):
        self.make_zip(
            "site.zip",
            [("index.html", "<h1>Hello</h1>")]
        )

        extract_zip(self.root, "site.zip", "extracted")

        with open(
            os.path.join(self.root, "extracted/index.html")
        ) as f:
            self.assertEqual(f.read(), "<h1>Hello</h1>")

    def test_extract_nested(self):
        self.make_zip(
            "site.zip",
            [("assets/css/style.css", "body {}")]
        )

        extract_zip(self.root, "site.zip", "extracted")

        self.assertTrue(
            os.path.isfile(
                os.path.join(
                    self.root,
                    "extracted/assets/css/style.css"
                )
            )
        )

    def test_reject_traversal(self):
        self.make_zip(
            "bad.zip",
            [("../escape.txt", "unsafe")]
        )

        with self.assertRaises(FileError):
            extract_zip(self.root, "bad.zip", "output")

        self.assertFalse(
            os.path.exists(os.path.join(self.root, "escape.txt"))
        )

    def test_reject_existing_destination(self):
        self.make_zip("site.zip", [("index.txt", "hello")])
        os.mkdir(os.path.join(self.root, "existing"))

        with self.assertRaisesRegex(
            FileError, "Destination already exists"
        ):
            extract_zip(self.root, "site.zip", "existing")

        self.assertTrue(
            os.path.isdir(
                os.path.join(self.root, "existing")
            )
        )
        self.assertFalse(
            os.path.exists(
                os.path.join(self.root, "existing", "index.txt")
            )
        )

    def test_reject_duplicate(self):
        path = os.path.join(self.root, "dup.zip")

        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("same.txt", "first")
            archive.writestr("same.txt", "second")

        with self.assertRaises(FileError):
            extract_zip(self.root, "dup.zip", "output")


    def test_failure_does_not_publish_partial_files(self):
        self.make_zip(
            "site.zip",
            [("index.html", "Test content")]
        )

        with patch(
            "safe_extract.zipfile.ZipFile.open",
            side_effect=OSError("Simulated ZIP read failure")
        ):
            with self.assertRaises(OSError):
                extract_zip(
                    self.root,
                    "site.zip",
                    "published"
                )

        self.assertFalse(
            os.path.exists(
                os.path.join(self.root, "published")
            )
        )

        leftovers = [
            name for name in os.listdir(self.root)
            if name.startswith(".plazapanel-extract-")
        ]

        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
