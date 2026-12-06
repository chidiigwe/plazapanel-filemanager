"""Live-code tests for the PlazaPanel file manager (web2 test site).

Unlike the offline suites in this directory (test_safe_*.py, which
exercise only the ``safe_*`` copies), this suite imports and runs the
LIVE modules from /opt/plazapanel -- site_socket dispatch, site_edit,
site_trash, site_transfer, site_upload policy, site_extract_zip,
selection_zip, file_worker, and the shell dispatch -- as the website
user web2, against the real web2 site root.

Run inside the hosting container as root (which drops to web2):

    runuser -u web2 -- python3 -B -m unittest -v test_live_filemanager

Or through the runner: bash run_live_tests.sh

All test artefacts live under web/plazapanel-live-tests,
django/plazapanel-live-tests, or the pilot workspace, are named
``lt-*``, and are removed by tearDownClass. No production site, no
user file, and no executable file is ever created, uploaded, or
requested over HTTP by these tests.
"""

import base64
import io
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import threading
import unittest
import zipfile

sys.path.insert(0, "/opt/plazapanel")

from live_test_config import (
    DJANGO_ROOT,
    DJANGO_SCRATCH,
    PILOT_HOME,
    PILOT_WORKSPACE,
    PREFIX,
    SCRATCH,
    SITE_ROOT,
    WEB_ROOT,
    WEB_SCRATCH,
)

PY = "/usr/bin/python3"
PANEL = "/opt/plazapanel"


def make_zip_bytes(entries):
    """Build a ZIP archive in memory from {arcname: bytes}."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def write_file(path, data):
    with open(path, "wb") as handle:
        handle.write(data)


class LiveTestCase(unittest.TestCase):
    """Common scratch setup/teardown for the web2 live tests."""

    @classmethod
    def setUpClass(cls):
        # The runner is the website user (web2); the scratch trees
        # are owned by it, which the live modules require.
        for scratch in (WEB_SCRATCH, DJANGO_SCRATCH):
            os.makedirs(scratch, exist_ok=True)
        write_file(
            os.path.join(WEB_SCRATCH, PREFIX + "seed.txt"),
            b"live test seed\n",
        )

    @classmethod
    def tearDownClass(cls):
        # Sweep any test trash items left behind by a failing test,
        # then remove the scratch trees. Pre-existing trash items
        # (anything not named lt-*) are never touched.
        try:
            from site_trash import list_trash, purge_trash_files
            from site_trash import restore_from_trash

            for root in (SITE_ROOT, DJANGO_ROOT):
                try:
                    items = list_trash(root).get("items", [])
                except (OSError, ValueError):
                    continue
                file_ids = []
                folder_ids = []
                for item in items:
                    if not item["name"].startswith(PREFIX):
                        continue
                    if item["type"] == "file":
                        file_ids.append(item["id"])
                    else:
                        folder_ids.append(item["id"])
                if file_ids:
                    purge_trash_files(root, file_ids)
                for item_id in folder_ids:
                    try:
                        record = restore_from_trash(root, item_id)
                    except (OSError, ValueError):
                        continue
                    restored = os.path.join(
                        root, record["directory"], record["name"]
                    )
                    shutil.rmtree(restored, ignore_errors=True)
        finally:
            shutil.rmtree(WEB_SCRATCH, ignore_errors=True)
            shutil.rmtree(DJANGO_SCRATCH, ignore_errors=True)

    def web(self, name):
        return os.path.join(WEB_SCRATCH, name)

    def django(self, name):
        return os.path.join(DJANGO_SCRATCH, name)


class LiveModuleTests(LiveTestCase):
    """Live site_* modules called in-process as web2."""

    def test_edit_read_save_roundtrip_and_conflict(self):
        from site_edit import read_text, save_text

        directory = "web/" + SCRATCH
        from site_create_file import create_file

        self.assertTrue(
            create_file(SITE_ROOT, directory, PREFIX + "edit.txt")["ok"]
        )
        first = read_text(SITE_ROOT, directory, PREFIX + "edit.txt")
        self.assertTrue(first["ok"])
        self.assertEqual(first["content"], "")

        saved = save_text(
            SITE_ROOT, directory, PREFIX + "edit.txt",
            "Hello from the live test", first["version"], first["inode"],
        )
        self.assertTrue(saved["ok"])

        second = read_text(SITE_ROOT, directory, PREFIX + "edit.txt")
        self.assertEqual(second["content"], "Hello from the live test")

        # A stale version is a conflict, not a silent overwrite.
        conflict = save_text(
            SITE_ROOT, directory, PREFIX + "edit.txt",
            "stale write", first["version"], first["inode"],
        )
        self.assertFalse(conflict["ok"])
        self.assertTrue(conflict.get("conflict"))

        # The conflicting write changed nothing.
        third = read_text(SITE_ROOT, directory, PREFIX + "edit.txt")
        self.assertEqual(third["content"], "Hello from the live test")

    def test_edit_refuses_protected_and_executable_names(self):
        from site_create_file import create_file
        from site_edit import read_text

        directory = "web/" + SCRATCH
        for name in (
            PREFIX + "evil.php",
            "settings.py",
            ".env",
            PREFIX + "note.db",
        ):
            with self.assertRaises(ValueError, msg=name):
                create_file(SITE_ROOT, directory, name)
        with self.assertRaises(ValueError):
            read_text(SITE_ROOT, directory, PREFIX + "evil.php")

    def test_edit_refuses_oversize_and_binary_content(self):
        from site_create_file import create_file
        from site_edit import read_text, save_text

        directory = "web/" + SCRATCH
        create_file(SITE_ROOT, directory, PREFIX + "big.txt")
        first = read_text(SITE_ROOT, directory, PREFIX + "big.txt")
        with self.assertRaises(ValueError):
            save_text(
                SITE_ROOT, directory, PREFIX + "big.txt",
                "x" * (256 * 1024 + 1), first["version"], first["inode"],
            )
        with self.assertRaises(ValueError):
            save_text(
                SITE_ROOT, directory, PREFIX + "big.txt",
                "bad\x00content", first["version"], first["inode"],
            )

    def test_mkdir_and_create_file_duplicates(self):
        from site_create_file import create_file
        from site_mkdir import create_folder

        directory = "web/" + SCRATCH
        self.assertTrue(
            create_folder(SITE_ROOT, directory, PREFIX + "dir")["ok"]
        )
        duplicate = create_folder(SITE_ROOT, directory, PREFIX + "dir")
        self.assertFalse(duplicate["ok"])
        self.assertTrue(
            create_file(
                SITE_ROOT, directory, PREFIX + "dup.txt"
            )["ok"]
        )
        duplicate = create_file(SITE_ROOT, directory, PREFIX + "dup.txt")
        self.assertFalse(duplicate["ok"])
        with self.assertRaises(ValueError):
            create_folder(SITE_ROOT, directory, "../escape")
        with self.assertRaises(ValueError):
            create_folder(SITE_ROOT, "../escape", PREFIX + "dir")

    def test_rename_and_executable_rename_refused(self):
        from site_create_file import create_file
        from site_rename import rename_item

        directory = "web/" + SCRATCH
        create_file(SITE_ROOT, directory, PREFIX + "rename.txt")
        create_file(SITE_ROOT, directory, PREFIX + "taken.txt")
        result = rename_item(
            SITE_ROOT, directory,
            PREFIX + "rename.txt", PREFIX + "renamed.txt",
        )
        self.assertTrue(result["ok"])
        self.assertTrue(os.path.exists(self.web(PREFIX + "renamed.txt")))
        # Renaming onto an existing name is refused, not overwriting.
        result = rename_item(
            SITE_ROOT, directory,
            PREFIX + "renamed.txt", PREFIX + "taken.txt",
        )
        self.assertFalse(result["ok"])
        # Renaming into a PHP-family extension is refused.
        with self.assertRaises(ValueError):
            rename_item(
                SITE_ROOT, directory,
                PREFIX + "renamed.txt", PREFIX + "renamed.php",
            )
        # Renaming a missing file raises.
        with self.assertRaises(OSError):
            rename_item(
                SITE_ROOT, directory,
                PREFIX + "missing.txt", PREFIX + "other.txt",
            )
        # A same-name rename is a no-op refusal.
        result = rename_item(
            SITE_ROOT, directory,
            PREFIX + "renamed.txt", PREFIX + "renamed.txt",
        )
        self.assertFalse(result["ok"])

    def test_download_roundtrip(self):
        from site_download import read_site_download

        directory = "web/" + SCRATCH
        write_file(self.web(PREFIX + "dl.txt"), b"download me\n")
        result = read_site_download(
            SITE_ROOT, directory, PREFIX + "dl.txt"
        )
        self.assertTrue(result["ok"])
        self.assertEqual(
            base64.b64decode(result["content"]), b"download me\n"
        )
        self.assertEqual(result["size"], 12)
        # A directory cannot be downloaded, even when it exists.
        os.makedirs(self.web(PREFIX + "dl-dir"), exist_ok=True)
        with self.assertRaises(ValueError):
            read_site_download(SITE_ROOT, directory, PREFIX + "dl-dir")
        with self.assertRaises(OSError):
            read_site_download(SITE_ROOT, directory, PREFIX + "nope.txt")
        with self.assertRaises(ValueError):
            read_site_download(SITE_ROOT, "../escape", PREFIX + "dl.txt")

    def test_transfer_copy_move_and_guards(self):
        from site_transfer import transfer

        directory = "web/" + SCRATCH
        write_file(self.web(PREFIX + "copy.txt"), b"copy me\n")
        os.makedirs(self.web(PREFIX + "tree/sub"), exist_ok=True)
        write_file(self.web(PREFIX + "tree/sub/nested.txt"), b"nested\n")
        # Transfer never creates the destination folder; it must exist.
        os.makedirs(self.web(PREFIX + "dest"), exist_ok=True)

        result = transfer(
            SITE_ROOT, directory, "web/" + SCRATCH + "/"
            + PREFIX + "dest",
            [PREFIX + "copy.txt", PREFIX + "tree"], "copy_selected",
        )
        self.assertTrue(result["ok"])
        self.assertTrue(os.path.exists(
            self.web(PREFIX + "dest/" + PREFIX + "copy.txt")
        ))
        self.assertTrue(os.path.exists(
            self.web(PREFIX + "dest/" + PREFIX + "tree/sub/nested.txt")
        ))
        # The source is untouched by a copy.
        self.assertTrue(os.path.exists(self.web(PREFIX + "copy.txt")))

        # The source is untouched by a copy, so remove it before
        # moving the copy back, or the destination already holds it.
        os.unlink(self.web(PREFIX + "copy.txt"))
        result = transfer(
            SITE_ROOT, "web/" + SCRATCH + "/" + PREFIX + "dest",
            directory, [PREFIX + "copy.txt"], "move_selected",
        )
        self.assertTrue(result["ok"])
        self.assertFalse(os.path.exists(
            self.web(PREFIX + "dest/" + PREFIX + "copy.txt")
        ))
        self.assertTrue(os.path.exists(self.web(PREFIX + "copy.txt")))

        # Copying onto an existing name in a different folder is
        # refused (a copy into the same folder is refused earlier,
        # by the different-destination guard below).
        transfer(
            SITE_ROOT, directory,
            "web/" + SCRATCH + "/" + PREFIX + "dest",
            [PREFIX + "copy.txt"], "copy_selected",
        )
        with self.assertRaises(FileExistsError):
            transfer(
                SITE_ROOT, directory,
                "web/" + SCRATCH + "/" + PREFIX + "dest",
                [PREFIX + "copy.txt"], "copy_selected",
            )
        # Copying into the same directory is refused.
        with self.assertRaises(ValueError):
            transfer(
                SITE_ROOT, directory, directory,
                [PREFIX + "copy.txt"], "copy_selected",
            )
        # A folder cannot be moved into itself.
        with self.assertRaises(ValueError):
            transfer(
                SITE_ROOT, directory,
                "web/" + SCRATCH + "/" + PREFIX + "tree",
                [PREFIX + "tree"], "move_selected",
            )
        # A PHP file may not be moved or copied into the web docroot.
        write_file(self.django(PREFIX + "move.php"), b"<?php\n")
        with self.assertRaises(ValueError):
            transfer(
                SITE_ROOT, "django/" + SCRATCH, directory,
                [PREFIX + "move.php"], "move_selected",
            )
        with self.assertRaises(ValueError):
            transfer(
                SITE_ROOT, "django/" + SCRATCH, directory,
                [PREFIX + "move.php"], "copy_selected",
            )
        os.unlink(self.django(PREFIX + "move.php"))

    def test_trash_full_lifecycle(self):
        from site_trash import (
            list_trash,
            move_to_trash,
            purge_trash_files,
            restore_from_trash,
        )

        directory = "web/" + SCRATCH
        write_file(self.web(PREFIX + "trash.txt"), b"trash me\n")
        os.makedirs(self.web(PREFIX + "trashdir"), exist_ok=True)
        write_file(self.web(PREFIX + "trashdir/inner.txt"), b"inner\n")

        result = move_to_trash(
            SITE_ROOT, directory,
            [PREFIX + "trash.txt", PREFIX + "trashdir"],
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 2)
        self.assertFalse(os.path.exists(self.web(PREFIX + "trash.txt")))

        items = {
            item["name"]: item
            for item in list_trash(SITE_ROOT)["items"]
        }
        self.assertIn(PREFIX + "trash.txt", items)
        self.assertIn(PREFIX + "trashdir", items)
        self.assertEqual(items[PREFIX + "trash.txt"]["type"], "file")
        self.assertEqual(items[PREFIX + "trashdir"]["type"], "folder")

        # Folders can be purged too, with their contents: the file
        # and the folder are both permanently deleted.
        purged = purge_trash_files(
            SITE_ROOT,
            [items[PREFIX + "trash.txt"]["id"],
             items[PREFIX + "trashdir"]["id"]],
        )
        self.assertEqual(purged["deleted_count"], 2)
        self.assertEqual(purged["failed_count"], 0)
        self.assertEqual(purged["failed"], [])
        self.assertFalse(os.path.exists(self.web(PREFIX + "trashdir")))
        remaining = {
            item["name"]
            for item in list_trash(SITE_ROOT)["items"]
        }
        self.assertNotIn(PREFIX + "trash.txt", remaining)
        self.assertNotIn(PREFIX + "trashdir", remaining)

        # The folder restores to its original directory, intact.
        os.makedirs(self.web(PREFIX + "trashdir"), exist_ok=True)
        write_file(self.web(PREFIX + "trashdir/inner.txt"), b"inner\n")
        result = move_to_trash(
            SITE_ROOT, directory, [PREFIX + "trashdir"],
        )
        self.assertTrue(result["ok"])
        items = {
            item["name"]: item
            for item in list_trash(SITE_ROOT)["items"]
        }
        restored = restore_from_trash(
            SITE_ROOT, items[PREFIX + "trashdir"]["id"]
        )
        self.assertTrue(restored["ok"])
        self.assertTrue(os.path.exists(
            self.web(PREFIX + "trashdir/inner.txt")
        ))
        # Leave the restored folder for tearDown cleanup.
        shutil.rmtree(self.web(PREFIX + "trashdir"))

    def test_trash_purge_folder_with_symlink_fails_by_name(self):
        from site_trash import (
            list_trash,
            move_to_trash,
            purge_trash_files,
        )

        directory = "web/" + SCRATCH
        folder = self.web(PREFIX + "linkdir")
        os.makedirs(folder, exist_ok=True)
        write_file(folder + "/inner.txt", b"inner\n")
        os.symlink("inner.txt", folder + "/link.txt")

        result = move_to_trash(
            SITE_ROOT, directory, [PREFIX + "linkdir"],
        )
        self.assertTrue(result["ok"])
        items = {
            item["name"]: item
            for item in list_trash(SITE_ROOT)["items"]
        }
        self.assertIn(PREFIX + "linkdir", items)

        # A folder containing a symlink is refused, and the failure
        # names the folder and says why -- never a raw trash ID.
        purged = purge_trash_files(
            SITE_ROOT, [items[PREFIX + "linkdir"]["id"]],
        )
        self.assertEqual(purged["deleted_count"], 0)
        self.assertEqual(purged["failed_count"], 1)
        self.assertEqual(purged["failed"][0]["name"], PREFIX + "linkdir")
        self.assertIn("symlink", purged["failed"][0]["reason"])

        # The folder stays in the trash, still restorable.
        remaining = {
            item["name"]
            for item in list_trash(SITE_ROOT)["items"]
        }
        self.assertIn(PREFIX + "linkdir", remaining)

    def test_trash_rejects_bad_selection(self):
        from site_trash import move_to_trash

        directory = "web/" + SCRATCH
        with self.assertRaises(ValueError):
            move_to_trash(SITE_ROOT, directory, [])
        with self.assertRaises(ValueError):
            move_to_trash(
                SITE_ROOT, directory,
                [PREFIX + "a.txt", PREFIX + "a.txt"],
            )
        with self.assertRaises(ValueError):
            move_to_trash(SITE_ROOT, directory, ["../escape.txt"])
        # A missing file raises OSError from the validation stat.
        with self.assertRaises(OSError):
            move_to_trash(SITE_ROOT, directory, [PREFIX + "missing.txt"])

    def test_django_trash_full_lifecycle(self):
        # The Django workspace has its own trash directory; without
        # it every trash operation on the Django socket fails.
        # The trash root here is the Django workspace itself, so the
        # directory is relative to it (just the scratch folder).
        from site_trash import (
            list_trash,
            move_to_trash,
            purge_trash_files,
            restore_from_trash,
        )

        directory = SCRATCH
        write_file(self.django(PREFIX + "dtrash.txt"), b"dtrash\n")
        result = move_to_trash(
            DJANGO_ROOT, directory, [PREFIX + "dtrash.txt"]
        )
        self.assertTrue(result["ok"])
        items = {
            item["name"]: item
            for item in list_trash(DJANGO_ROOT)["items"]
        }
        self.assertIn(PREFIX + "dtrash.txt", items)
        purged = purge_trash_files(
            DJANGO_ROOT, [items[PREFIX + "dtrash.txt"]["id"]]
        )
        self.assertEqual(purged["deleted_count"], 1)
        self.assertEqual(purged["failed_count"], 0)

    def test_selection_zip(self):
        from safe_mutations import FileError
        from selection_zip import create_selection_zip

        directory = "web/" + SCRATCH
        write_file(self.web(PREFIX + "zip-a.txt"), b"a\n")
        os.makedirs(self.web(PREFIX + "zipdir"), exist_ok=True)
        write_file(self.web(PREFIX + "zipdir/b.txt"), b"b\n")

        result = create_selection_zip(
            SITE_ROOT, directory,
            [PREFIX + "zip-a.txt", PREFIX + "zipdir"],
            PREFIX + "out.zip",
        )
        self.assertEqual(result, PREFIX + "out.zip")
        with zipfile.ZipFile(self.web(PREFIX + "out.zip")) as archive:
            names = set(archive.namelist())
            self.assertEqual(
                archive.read(PREFIX + "zip-a.txt"), b"a\n"
            )
            self.assertEqual(
                archive.read(PREFIX + "zipdir/b.txt"), b"b\n"
            )
        self.assertIn(PREFIX + "zip-a.txt", names)
        self.assertIn(PREFIX + "zipdir/", names)
        self.assertIn(PREFIX + "zipdir/b.txt", names)
        with self.assertRaises(FileError):
            create_selection_zip(
                SITE_ROOT, directory,
                [PREFIX + "zip-a.txt", PREFIX + "out.zip"],
                PREFIX + "out.zip",
            )

    def test_upload_policy_live_paths(self):
        from upload_policy import (
            BlockedExecutableError,
            check_filename,
            extension_of,
            is_public_web_root,
            is_web_directory,
        )
        from pathlib import Path

        self.assertEqual(extension_of(".php"), ".php")
        self.assertEqual(extension_of("archive.tar.php"), ".php")
        self.assertEqual(extension_of("photo.JPG"), ".jpg")
        self.assertEqual(extension_of("noext"), "")
        self.assertTrue(is_public_web_root(Path(WEB_ROOT)))
        self.assertFalse(is_public_web_root(Path(DJANGO_ROOT)))
        self.assertTrue(is_web_directory("web"))
        self.assertTrue(is_web_directory("web/sub"))
        self.assertFalse(is_web_directory("django"))
        # PHP-family extensions are blocked everywhere.
        for name in ("a.php", "a.PHP", "a.phtml", "a.php5", "a.phar"):
            with self.assertRaises(BlockedExecutableError, msg=name):
                check_filename(name, public_web=False)
            with self.assertRaises(BlockedExecutableError, msg=name):
                check_filename(name, public_web=True)
        # Other script extensions are blocked only in the web docroot.
        for name in ("a.sh", "a.cgi", "a.pl"):
            with self.assertRaises(BlockedExecutableError, msg=name):
                check_filename(name, public_web=True)
            check_filename(name, public_web=False)
        # .py is allowed everywhere, including the web docroot
        # (user decision, Dec 6, 2026).
        check_filename("a.py", public_web=True)
        check_filename("a.py", public_web=False)
        check_filename("a.txt", public_web=True)
        check_filename("a.txt", public_web=False)


class LiveExtractCliTests(LiveTestCase):
    """site_extract_zip.py as a subprocess, as web2."""

    def run_extract(self, root, directory, archive, destination, apply):
        command = [
            PY, PANEL + "/site_extract_zip.py",
            "--root", root,
            "--directory", directory,
            "--archive", archive,
            "--destination", destination,
        ]
        if apply:
            command.append("--apply")
        return subprocess.run(
            command, capture_output=True, text=True, timeout=60
        )

    def test_extract_preview_then_apply(self):
        directory = SCRATCH
        zip_name = PREFIX + "src.zip"
        write_file(
            self.web(zip_name),
            make_zip_bytes({
                "hello.txt": b"hello\n",
                "nested/inner.txt": b"inner\n",
            }),
        )
        preview = self.run_extract(
            WEB_ROOT, directory, zip_name, PREFIX + "extracted", False
        )
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("VALIDATION PASSED", preview.stdout)
        self.assertFalse(os.path.exists(self.web(PREFIX + "extracted")))

        applied = self.run_extract(
            WEB_ROOT, directory, zip_name, PREFIX + "extracted", True
        )
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertIn("SUCCESS", applied.stdout)
        with open(self.web(PREFIX + "extracted/hello.txt"), "rb") as fh:
            self.assertEqual(fh.read(), b"hello\n")
        with open(
            self.web(PREFIX + "extracted/nested/inner.txt"), "rb"
        ) as fh:
            self.assertEqual(fh.read(), b"inner\n")

        # The destination already exists; a second apply is refused.
        again = self.run_extract(
            WEB_ROOT, directory, zip_name, PREFIX + "extracted", True
        )
        self.assertNotEqual(again.returncode, 0)

    def test_extract_refuses_executable_traversal_and_symlink(self):
        directory = SCRATCH
        cases = {
            PREFIX + "php.zip": {"evil.php": b"<?php\n"},
            PREFIX + "trav.zip": {"../evil.txt": b"x\n"},
            PREFIX + "abs.zip": {"/etc/evil.txt": b"x\n"},
        }
        for name, entries in cases.items():
            write_file(self.web(name), make_zip_bytes(entries))
            result = self.run_extract(
                WEB_ROOT, directory, name, PREFIX + "nope", True
            )
            self.assertNotEqual(result.returncode, 0, name)
            self.assertFalse(os.path.exists(self.web(PREFIX + "nope")))

        # A symlink entry is a special file and is refused.
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            info = zipfile.ZipInfo("link.txt")
            info.create_system = 3
            info.external_attr = (0o120777 << 16)
            archive.writestr(info, "/etc/passwd")
        write_file(self.web(PREFIX + "sym.zip"), buffer.getvalue())
        result = self.run_extract(
            WEB_ROOT, directory, PREFIX + "sym.zip", PREFIX + "nope", True
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("special files", result.stderr)

        # The PHP refusal names the executable policy.
        result = self.run_extract(
            WEB_ROOT, directory, PREFIX + "php.zip", PREFIX + "nope2", True
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Executable file type", result.stderr)

    def test_extract_into_django_workspace(self):
        write_file(
            self.django(PREFIX + "src.zip"),
            make_zip_bytes({"app.py": b"print('hi')\n"}),
        )
        result = self.run_extract(
            DJANGO_ROOT, SCRATCH, PREFIX + "src.zip",
            PREFIX + "app", True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SUCCESS", result.stdout)
        with open(self.django(PREFIX + "app/app.py"), "rb") as fh:
            self.assertEqual(fh.read(), b"print('hi')\n")


class LiveFileWorkerTests(LiveTestCase):
    """file_worker.py as a subprocess, as web2."""

    def run_worker(self, root, directory, page, per_page):
        return subprocess.run(
            [PY, PANEL + "/file_worker.py", root, directory,
             str(page), str(per_page)],
            capture_output=True, text=True, timeout=30,
        )

    def test_list_and_pagination(self):
        for index in range(3):
            write_file(
                self.web(f"{PREFIX}page-{index}.txt"), b"x\n"
            )
        result = self.run_worker(
            SITE_ROOT, "web/" + SCRATCH, 1, 25
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        names = [entry["name"] for entry in payload["entries"]]
        self.assertIn(PREFIX + "page-0.txt", names)
        self.assertEqual(payload["total"], len(names))
        self.assertEqual(payload["per_page"], 25)

        one = self.run_worker(SITE_ROOT, "web/" + SCRATCH, 1, 25)
        payload = json.loads(one.stdout)
        self.assertEqual(payload["page"], 1)

    def test_list_rejects_bad_input(self):
        bad_page_size = self.run_worker(
            SITE_ROOT, "web/" + SCRATCH, 1, 30
        )
        self.assertNotEqual(bad_page_size.returncode, 0)
        traversal = self.run_worker(SITE_ROOT, "../escape", 1, 25)
        self.assertNotEqual(traversal.returncode, 0)
        beyond = self.run_worker(SITE_ROOT, "web/" + SCRATCH, 99, 25)
        self.assertNotEqual(beyond.returncode, 0)


def dispatch(payload, root=SITE_ROOT, serve_module="site_socket"):
    """Send one request through a live serve() over a socketpair."""
    module = __import__(serve_module)
    client, server = socket.socketpair()
    outcome = {}

    def run():
        try:
            module.serve(server, root)
        except Exception as exc:  # pragma: no cover - diagnostics
            outcome["error"] = repr(exc)
        finally:
            server.close()

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    try:
        client.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        data = bytearray()
        while True:
            chunk = client.recv(65536)
            if not chunk:
                break
            data.extend(chunk)
            if data.endswith(b"\n"):
                break
        return json.loads(bytes(data).decode("utf-8"))
    finally:
        client.close()
        worker.join(timeout=15)


class LiveDispatchTests(LiveTestCase):
    """site_socket.serve() dispatch over a socketpair, as web2."""

    def test_dispatch_list_and_folders(self):
        write_file(self.web(PREFIX + "listed.txt"), b"listed\n")
        os.makedirs(self.web(PREFIX + "folder"), exist_ok=True)
        listed = dispatch({
            "operation": "list",
            "directory": "web/" + SCRATCH,
            "page": 1, "per_page": 25,
        })
        self.assertTrue(listed["ok"], listed)
        names = [entry["name"] for entry in listed["entries"]]
        self.assertIn(PREFIX + "listed.txt", names)

        folders = dispatch({
            "operation": "list_folders",
            "directory": "web/" + SCRATCH,
            "page": 1,
        })
        self.assertTrue(folders["ok"], folders)
        self.assertIn(PREFIX + "folder", folders["folders"])

    def test_dispatch_edit_create_rename_download(self):
        directory = "web/" + SCRATCH
        created = dispatch({
            "operation": "create_file",
            "directory": directory, "name": PREFIX + "d.txt",
        })
        self.assertTrue(created["ok"], created)
        read = dispatch({
            "operation": "edit_read",
            "directory": directory, "name": PREFIX + "d.txt",
        })
        self.assertTrue(read["ok"])
        saved = dispatch({
            "operation": "edit_save",
            "directory": directory, "name": PREFIX + "d.txt",
            "content": "dispatch edit", "version": read["version"],
            "inode": read["inode"],
        })
        self.assertTrue(saved["ok"], saved)
        renamed = dispatch({
            "operation": "rename_item",
            "directory": directory,
            "old_name": PREFIX + "d.txt",
            "new_name": PREFIX + "d-renamed.txt",
        })
        self.assertTrue(renamed["ok"], renamed)
        downloaded = dispatch({
            "operation": "download_file",
            "directory": directory, "filename": PREFIX + "d-renamed.txt",
        })
        self.assertTrue(downloaded["ok"], downloaded)
        self.assertEqual(
            base64.b64decode(downloaded["content"]), b"dispatch edit"
        )

    def test_dispatch_trash_zip_copy_move(self):
        directory = "web/" + SCRATCH
        write_file(self.web(PREFIX + "z.txt"), b"z\n")
        zipped = dispatch({
            "operation": "zip_selected",
            "directory": directory,
            "names": [PREFIX + "z.txt"],
            "destination": PREFIX + "z.zip",
        })
        self.assertTrue(zipped["ok"], zipped)
        self.assertTrue(os.path.exists(self.web(PREFIX + "z.zip")))

        copied = dispatch({
            "operation": "copy_selected",
            "directory": directory,
            "destination": "web/" + SCRATCH + "/" + PREFIX + "copydest",
            "names": [PREFIX + "z.txt"],
        })
        # The destination folder must exist first; the worker does
        # not create it, so this copy is refused.
        self.assertFalse(copied["ok"])
        os.makedirs(self.web(PREFIX + "copydest"), exist_ok=True)
        copied = dispatch({
            "operation": "copy_selected",
            "directory": directory,
            "destination": "web/" + SCRATCH + "/" + PREFIX + "copydest",
            "names": [PREFIX + "z.txt"],
        })
        self.assertTrue(copied["ok"], copied)

        trashed = dispatch({
            "operation": "trash_selected",
            "directory": directory,
            "names": [PREFIX + "z.txt"],
        })
        self.assertTrue(trashed["ok"], trashed)
        listed = dispatch({"operation": "trash_list", "directory": ""})
        self.assertTrue(listed["ok"], listed)
        mine = [
            item for item in listed["items"]
            if item["name"] == PREFIX + "z.txt"
        ]
        self.assertEqual(len(mine), 1)
        restored = dispatch({
            "operation": "trash_restore",
            "directory": "", "item_id": mine[0]["id"],
        })
        self.assertTrue(restored["ok"], restored)
        trashed = dispatch({
            "operation": "trash_selected",
            "directory": directory,
            "names": [PREFIX + "z.txt"],
        })
        self.assertTrue(trashed["ok"], trashed)
        listed = dispatch({"operation": "trash_list", "directory": ""})
        mine = [
            item for item in listed["items"]
            if item["name"] == PREFIX + "z.txt"
        ]
        purged = dispatch({
            "operation": "trash_purge_files",
            "directory": "", "item_ids": [mine[0]["id"]],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], 1)

    def test_dispatch_rejects_malformed_requests(self):
        # These are refused by the dispatcher itself, which answers
        # with the generic denial.
        denied = [
            {"operation": "delete_everything", "directory": "web"},
            {"operation": "list", "directory": "web", "page": 1,
             "per_page": 25, "surprise": True},
            {"directory": "web"},
            {"operation": "list", "directory": "web",
             "page": 0, "per_page": 25},
            {"operation": "list", "directory": "web",
             "page": 1, "per_page": 30},
            {"operation": "trash_purge_files", "directory": "web",
             "item_ids": ["0" * 32]},
            {"operation": "trash_purge_files", "directory": "",
             "item_ids": ["not-an-id"]},
            {"operation": "edit_save", "directory": "web",
             "name": "x.txt", "content": "x",
             "version": "0" * 64, "inode": "not-an-int"},
        ]
        for payload in denied:
            reply = dispatch(payload)
            self.assertFalse(reply["ok"], payload)
            self.assertEqual(reply["error"], "Request denied", payload)
        # A traversal inside a list is refused by the listing worker,
        # which answers with its own error text, passed through.
        reply = dispatch({
            "operation": "list", "directory": "../escape",
            "page": 1, "per_page": 25,
        })
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "Invalid path component.")


class LiveShellDispatchTests(LiveTestCase):
    """site_socket_shell.serve() dispatch over a socketpair, as web2."""

    def setUp(self):
        os.makedirs(
            os.path.join(PILOT_HOME, PILOT_WORKSPACE), exist_ok=True
        )
        # The pilot workspace is not covered by the scratch-tree
        # teardown, so drop any leftover test file from an earlier
        # run before starting.
        stale = os.path.join(
            PILOT_HOME, PILOT_WORKSPACE, PREFIX + "shell.txt"
        )
        if os.path.exists(stale):
            os.unlink(stale)

    def tearDown(self):
        stale = os.path.join(
            PILOT_HOME, PILOT_WORKSPACE, PREFIX + "shell.txt"
        )
        if os.path.exists(stale):
            os.unlink(stale)

    def shell(self, payload):
        return dispatch(
            payload, root=PILOT_HOME, serve_module="site_socket_shell"
        )

    def test_shell_list_and_create(self):
        listed = self.shell({
            "operation": "list", "directory": "",
            "page": 1, "per_page": 25,
        })
        self.assertTrue(listed["ok"], listed)
        names = [entry["name"] for entry in listed["entries"]]
        self.assertIn(PILOT_WORKSPACE, names)

        created = self.shell({
            "operation": "create_file",
            "directory": PILOT_WORKSPACE, "name": PREFIX + "shell.txt",
        })
        self.assertTrue(created["ok"], created)
        listed = self.shell({
            "operation": "list", "directory": PILOT_WORKSPACE,
            "page": 1, "per_page": 25,
        })
        self.assertIn(
            PREFIX + "shell.txt",
            [entry["name"] for entry in listed["entries"]],
        )

    def test_shell_trash_lifecycle(self):
        write_file(
            os.path.join(
                PILOT_HOME, PILOT_WORKSPACE, PREFIX + "strash.txt"
            ),
            b"shell trash\n",
        )
        trashed = self.shell({
            "operation": "trash_selected",
            "directory": PILOT_WORKSPACE,
            "names": [PREFIX + "strash.txt"],
        })
        self.assertTrue(trashed["ok"], trashed)
        listed = self.shell({"operation": "trash_list", "directory": ""})
        mine = [
            item for item in listed["items"]
            if item["name"] == PREFIX + "strash.txt"
        ]
        self.assertEqual(len(mine), 1)
        purged = self.shell({
            "operation": "trash_purge_files",
            "directory": "", "item_ids": [mine[0]["id"]],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], 1)

    def test_shell_reserved_trash_path(self):
        denied = self.shell({
            "operation": "list", "directory": ".plazapanel-trash",
            "page": 1, "per_page": 25,
        })
        self.assertFalse(denied["ok"])
        denied = self.shell({
            "operation": "create_file",
            "directory": PILOT_WORKSPACE,
            "name": ".plazapanel-trash",
        })
        self.assertFalse(denied["ok"])
        denied = self.shell({
            "operation": "trash_selected",
            "directory": PILOT_WORKSPACE,
            "names": [".plazapanel-trash"],
        })
        self.assertFalse(denied["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
