import os
import tempfile
import unittest

from safe_mutations import (
    FileError,
    create_file,
    create_folder,
    read_file,
    save_file,
    rename_entry,
)


class FileManagerTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_and_edit(self):
        create_folder(self.root, "project")
        create_file(self.root, "project/example.txt")

        result = read_file(
            self.root,
            "project/example.txt"
        )

        self.assertEqual(result["content"], "")

        save_file(
            self.root,
            "project/example.txt",
            "Hello from PlazaPanel",
            result["version"]
        )

        updated = read_file(
            self.root,
            "project/example.txt"
        )

        self.assertEqual(
            updated["content"],
            "Hello from PlazaPanel"
        )

    def test_traversal_denied(self):
        with self.assertRaises(FileError):
            create_file(self.root, "../outside.txt")

    def test_symlink_denied(self):
        os.symlink("/etc", self.root + "/escape")

        with self.assertRaises(OSError):
            create_file(
                self.root,
                "escape/test.txt"
            )

    def test_conflicting_save_denied(self):
        create_file(self.root, "example.txt")

        original = read_file(
            self.root,
            "example.txt"
        )

        save_file(
            self.root,
            "example.txt",
            "First change",
            original["version"]
        )

        with self.assertRaises(FileError):
            save_file(
                self.root,
                "example.txt",
                "Second change",
                original["version"]
            )


    def test_rename_file(self):
        create_file(self.root, "old.txt")

        rename_entry(
            self.root,
            "old.txt",
            "new.txt"
        )

        self.assertFalse(
            os.path.exists(self.root + "/old.txt")
        )
        self.assertTrue(
            os.path.isfile(self.root + "/new.txt")
        )

    def test_rename_folder(self):
        create_folder(self.root, "old_folder")

        rename_entry(
            self.root,
            "old_folder",
            "new_folder"
        )

        self.assertTrue(
            os.path.isdir(self.root + "/new_folder")
        )

    def test_rename_cannot_overwrite(self):
        create_file(self.root, "first.txt")
        create_file(self.root, "second.txt")

        with self.assertRaises(FileError):
            rename_entry(
                self.root,
                "first.txt",
                "second.txt"
            )

        self.assertTrue(
            os.path.isfile(self.root + "/first.txt")
        )

    def test_rename_traversal_denied(self):
        create_file(self.root, "safe.txt")

        with self.assertRaises(FileError):
            rename_entry(
                self.root,
                "safe.txt",
                "../outside.txt"
            )

    def test_rename_symlink_denied(self):
        create_file(self.root, "safe.txt")
        os.symlink("safe.txt", self.root + "/link.txt")

        with self.assertRaises(FileError):
            rename_entry(
                self.root,
                "link.txt",
                "renamed.txt"
            )



if __name__ == "__main__":
    unittest.main(verbosity=2)
