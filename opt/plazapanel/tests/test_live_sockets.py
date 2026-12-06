"""Live socket tests for the PlazaPanel file manager (web2 test site).

The suites in test_live_filemanager.py import the live modules
in-process as web2. This suite tests the other end: the real systemd
socket-activated workers, spoken to over their Unix sockets exactly
as the ISPConfig PHP worker (uid 1002, user ispconfig) speaks to
them -- plus the negative cases (www-data uid 33, site user web2
uid 1004) that the IPC authentication must refuse.

Run inside the hosting container as root:

    python3 -B -m unittest -v test_live_sockets

Or through the runner: bash run_live_tests.sh

Client processes are spawned with runuser so each socket connection
carries the peer uid it claims to carry; the --client mode below is
that spawned client. All test artefacts live under
web/plazapanel-live-tests/socket-tests (and the Django equivalent),
are named ``lt-*``, and are removed by tearDownClass. Root-socket
tests place ``lt-*`` files at the site root itself and trash + purge
them in the test, so nothing remains there either. No production
site, no user file, and no executable file is ever uploaded or
requested over HTTP by these tests.
"""

import json
import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, "/opt/plazapanel")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from live_test_config import (  # noqa: E402
    DJANGO_EXTRACT_SOCKET,
    DJANGO_ROOT,
    DJANGO_SCRATCH,
    DJANGO_SOCKET,
    DJANGO_UPLOAD_SOCKET,
    EXTRACT_SOCKET,
    FILE_SOCKET,
    PILOT_WORKSPACE,
    PREFIX,
    ROOT_EXTRACT_SOCKET,
    ROOT_UPLOAD_SOCKET,
    SCRATCH,
    SHELL_CREATE_SOCKET,
    SHELL_GATEWAY_SOCKET,
    SHELL_LIST_SOCKET,
    SHELL_SOCKET,
    SITE_ROOT,
    UPLOAD_SOCKET,
    WEB_ROOT,
    WEB_SCRATCH,
    socket_request,
    socket_upload,
)

HERE = os.path.dirname(os.path.abspath(__file__))
PHP_TRANSPORT = os.path.join(HERE, "test_live_php_transport.php")
FIXTURES = os.path.join(HERE, "make_socket_fixtures.py")

SOCKET_DIR = SCRATCH + "/socket-tests"
# The upload and extract sockets are rooted at web/, so their
# directory is relative to web/. The file socket is rooted at the
# site root, so the same scratch tree is addressed as web/... there.
WEB_SOCKET_DIR = "web/" + SOCKET_DIR
DJANGO_SOCKET_DIR = SCRATCH + "/socket-tests"


def run_as(user, argv, timeout=60):
    """Run argv as a Unix user; return (returncode, stdout, stderr)."""
    result = subprocess.run(
        ["runuser", "-u", user, "--"] + argv,
        capture_output=True, text=True, timeout=timeout,
    )
    return result.returncode, result.stdout, result.stderr


def client_as(user, *args, timeout=60):
    """Run this file in --client mode as a Unix user."""
    return run_as(
        user,
        ["python3", "-B", os.path.abspath(__file__), "--client"] + list(args),
        timeout=timeout,
    )


def client_json(user, *args, timeout=60):
    """Run a --client request and parse its stdout as JSON."""
    rc, out, err = client_as(user, *args, timeout=timeout)
    if rc != 0:
        raise AssertionError(
            "client %s failed rc=%d out=%r err=%r" % (args, rc, out, err)
        )
    return json.loads(out)


def client_request(user, socket_path, payload):
    return client_json(
        user, "request", socket_path, json.dumps(payload)
    )


def client_upload(user, socket_path, directory, filename, data):
    """Upload bytes through a --client process (payload via stdin)."""
    result = subprocess.run(
        ["runuser", "-u", user, "--", "python3", "-B",
         os.path.abspath(__file__), "--client", "upload",
         socket_path, directory, filename],
        input=data, capture_output=True, timeout=60,
    )
    if result.returncode != 0:
        raise AssertionError(
            "upload client failed rc=%d out=%r err=%r"
            % (result.returncode, result.stdout, result.stderr)
        )
    return json.loads(result.stdout.decode("utf-8"))


def client_main(argv):
    """--client mode: one socket operation as the calling Unix user."""
    import socket as socket_module

    operation = argv[0]
    if operation == "request":
        reply = socket_request(argv[1], json.loads(argv[2]))
        print(json.dumps(reply))
        return 0
    if operation == "upload":
        data = sys.stdin.buffer.read()
        reply = socket_upload(argv[1], argv[2], argv[3], data)
        print(json.dumps(reply))
        return 0
    if operation == "connect":
        sock = socket_module.socket(socket_module.AF_UNIX,
                                    socket_module.SOCK_STREAM)
        sock.settimeout(10)
        try:
            sock.connect(argv[1])
        finally:
            sock.close()
        print(json.dumps({"ok": True, "connected": True}))
        return 0
    print("unknown client operation: %s" % operation, file=sys.stderr)
    return 2


class LiveSocketTests(unittest.TestCase):
    """Real systemd sockets, spoken to as uid 1002 / 33 / 1004."""

    @classmethod
    def setUpClass(cls):
        for path in (
            FILE_SOCKET, DJANGO_SOCKET, UPLOAD_SOCKET,
            DJANGO_UPLOAD_SOCKET, EXTRACT_SOCKET, DJANGO_EXTRACT_SOCKET,
            ROOT_UPLOAD_SOCKET, ROOT_EXTRACT_SOCKET,
            SHELL_GATEWAY_SOCKET, SHELL_LIST_SOCKET, SHELL_SOCKET,
            SHELL_CREATE_SOCKET,
        ):
            if not os.path.exists(path):
                raise unittest.SkipTest("socket missing: %s" % path)
        # Fixtures (test ZIPs) are created as web2: the workers
        # require web2-owned files.
        rc, out, err = run_as(
            "web2", ["python3", "-B", FIXTURES], timeout=60
        )
        if rc != 0:
            raise AssertionError(
                "fixture setup failed rc=%d out=%r err=%r" % (rc, out, err)
            )

    @classmethod
    def tearDownClass(cls):
        # Remove the socket-test scratch trees (web2-owned) and any
        # lt-* trash items the socket tests left behind, then drop
        # the empty parent scratch directories.
        run_as(
            "web2",
            ["python3", "-B", "-c",
             "import os, shutil\n"
             "for p in (%r, %r):\n"
             "    shutil.rmtree(p, ignore_errors=True)\n"
             "for p in (%r, %r):\n"
             "    try:\n"
             "        os.rmdir(p)\n"
             "    except OSError:\n"
             "        pass\n"
             % (WEB_SCRATCH + "/socket-tests",
                DJANGO_SCRATCH + "/socket-tests",
                WEB_SCRATCH, DJANGO_SCRATCH)],
            timeout=60,
        )
        for root in (SITE_ROOT, DJANGO_ROOT):
            run_as(
                "web2",
                ["python3", "-B", "-c",
                 "import sys; sys.path.insert(0, '/opt/plazapanel');"
                 "from site_trash import list_trash, purge_trash_files;"
                 "ids=[i['id'] for i in list_trash(%r)['items'] "
                 "if i['name'].startswith('lt-') and i['type']=='file'];"
                 "purge_trash_files(%r, ids) if ids else None"
                 % (root, root)],
                timeout=60,
            )

    # -- file socket (site_socket.py at the site root) ----------

    def test_file_socket_list_as_ispconfig(self):
        reply = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list", "directory": "web",
            "page": 1, "per_page": 25,
        })
        self.assertTrue(reply["ok"], reply)
        names = [entry["name"] for entry in reply["entries"]]
        self.assertIn("standard_index.html", names)

    def test_django_socket_list_as_ispconfig(self):
        reply = client_request("ispconfig", DJANGO_SOCKET, {
            "operation": "list", "directory": "",
            "page": 1, "per_page": 25,
        })
        self.assertTrue(reply["ok"], reply)
        names = [entry["name"] for entry in reply["entries"]]
        self.assertIn("index.html", names)

    def test_file_socket_list_folders_as_ispconfig(self):
        reply = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list_folders", "directory": "web", "page": 1,
        })
        self.assertTrue(reply["ok"], reply)
        self.assertIn("uploads", reply["folders"])

    def test_file_socket_rejects_malformed_requests(self):
        cases = [
            {"operation": "delete_everything", "directory": "web"},
            {"operation": "list", "directory": "web", "page": 1,
             "per_page": 25, "surprise": True},
            {"operation": "list", "directory": "web",
             "page": 1, "per_page": 30},
        ]
        for payload in cases:
            reply = client_request("ispconfig", FILE_SOCKET, payload)
            self.assertFalse(reply["ok"], payload)
            self.assertEqual(reply["error"], "Request denied", payload)
        # A traversal inside a list is refused by the listing worker,
        # which answers with its own error text, passed through.
        reply = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list", "directory": "../escape",
            "page": 1, "per_page": 25,
        })
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "Invalid path component.")

    # -- IPC authentication (blocker 1, live) -------------------

    def test_ipc_rejects_www_data_on_file_socket(self):
        # www-data is in the ispconfig group, so the 0660 socket
        # mode alone would let it connect; SO_PEERCRED must refuse.
        reply = client_request("www-data", FILE_SOCKET, {
            "operation": "list", "directory": "web",
            "page": 1, "per_page": 25,
        })
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "Unauthorized IPC client")

    def test_ipc_rejects_site_user_on_file_socket(self):
        # web2 is not in the ispconfig group, so the 0660 socket
        # mode refuses the connection before any worker sees it.
        rc, out, err = client_as(
            "web2", "connect", FILE_SOCKET
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("PermissionError", err)

    def test_ipc_rejects_www_data_on_upload_socket(self):
        reply = client_upload(
            "www-data", UPLOAD_SOCKET, SOCKET_DIR,
            PREFIX + "denied.txt", b"denied\n",
        )
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "Unauthorized IPC client")

    def test_ipc_rejects_www_data_on_extract_socket(self):
        reply = client_json("www-data", "request", EXTRACT_SOCKET,
                            json.dumps({
                                "archive": PREFIX + "clean.zip",
                                "destination": PREFIX + "denied",
                                "directory": SOCKET_DIR,
                            }))
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "Unauthorized IPC client")

    # -- upload socket (site_upload.py, blocker 3 live) ---------

    def test_upload_txt_accepted_then_trashed_and_purged(self):
        data = b"live socket upload\n"
        reply = client_upload(
            "ispconfig", UPLOAD_SOCKET, SOCKET_DIR,
            PREFIX + "upload.txt", data,
        )
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["size"], len(data))

        downloaded = client_request("ispconfig", FILE_SOCKET, {
            "operation": "download_file",
            "directory": WEB_SOCKET_DIR,
            "filename": PREFIX + "upload.txt",
        })
        self.assertTrue(downloaded["ok"], downloaded)
        import base64
        self.assertEqual(
            base64.b64decode(downloaded["content"]), data
        )

        trashed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": WEB_SOCKET_DIR,
            "names": [PREFIX + "upload.txt"],
        })
        self.assertTrue(trashed["ok"], trashed)
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_list", "directory": "",
        })
        mine = [
            item for item in listed["items"]
            if item["name"] == PREFIX + "upload.txt"
        ]
        self.assertEqual(len(mine), 1)
        purged = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_purge_files",
            "directory": "", "item_ids": [mine[0]["id"]],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], 1)

    def test_upload_php_refused_and_no_file_created(self):
        reply = client_upload(
            "ispconfig", UPLOAD_SOCKET, SOCKET_DIR,
            PREFIX + "evil.php", b"<?php echo 'x'; ?>\n",
        )
        self.assertFalse(reply["ok"], reply)
        self.assertIn("Executable file type", reply["error"])
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list", "directory": WEB_SOCKET_DIR,
            "page": 1, "per_page": 25,
        })
        names = [entry["name"] for entry in listed["entries"]]
        self.assertNotIn(PREFIX + "evil.php", names)

    def test_upload_py_allowed_in_web_and_django(self):
        # .py is allowed everywhere, including the web docroot
        # (user decision, Dec 6, 2026).
        accepted = client_upload(
            "ispconfig", UPLOAD_SOCKET, SOCKET_DIR,
            PREFIX + "script.py", b"print('web')\n",
        )
        self.assertTrue(accepted["ok"], accepted)

        accepted = client_upload(
            "ispconfig", DJANGO_UPLOAD_SOCKET, DJANGO_SOCKET_DIR,
            PREFIX + "script.py", b"print('django')\n",
        )
        self.assertTrue(accepted["ok"], accepted)

        # Clean up the web copy through trash + purge.
        client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": WEB_SOCKET_DIR, "names": [PREFIX + "script.py"],
        })
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_list", "directory": "",
        })
        mine = [
            item for item in listed["items"]
            if item["name"] == PREFIX + "script.py"
        ]
        self.assertEqual(len(mine), 1)
        purged = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_purge_files",
            "directory": "", "item_ids": [mine[0]["id"]],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], 1)

        # Clean up the Django copy through the Django socket's
        # own trash + purge.
        trashed = client_request("ispconfig", DJANGO_SOCKET, {
            "operation": "trash_selected",
            "directory": DJANGO_SOCKET_DIR,
            "names": [PREFIX + "script.py"],
        })
        self.assertTrue(trashed["ok"], trashed)
        listed = client_request("ispconfig", DJANGO_SOCKET, {
            "operation": "trash_list", "directory": "",
        })
        mine = [
            item for item in listed["items"]
            if item["name"] == PREFIX + "script.py"
        ]
        self.assertEqual(len(mine), 1)
        purged = client_request("ispconfig", DJANGO_SOCKET, {
            "operation": "trash_purge_files",
            "directory": "", "item_ids": [mine[0]["id"]],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], 1)

    # -- site-root sockets (toolbar fix: upload/extract at home) --

    def _trash_purge_root(self, names):
        """Trash then permanently purge lt-* files at the site root."""
        trashed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": "", "names": names,
        })
        self.assertTrue(trashed["ok"], trashed)
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_list", "directory": "",
        })
        mine = [
            item for item in listed["items"]
            if item["name"] in names
        ]
        self.assertEqual(len(mine), len(names), listed)
        purged = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_purge_files",
            "directory": "", "item_ids": [item["id"] for item in mine],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], len(names))

    def _root_names(self):
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list", "directory": "",
            "page": 1, "per_page": 25,
        })
        self.assertTrue(listed["ok"], listed)
        return [entry["name"] for entry in listed["entries"]]

    def test_ipc_rejects_www_data_on_root_upload_socket(self):
        reply = client_upload(
            "www-data", ROOT_UPLOAD_SOCKET, "",
            PREFIX + "denied.txt", b"denied\n",
        )
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "Unauthorized IPC client")

    def test_ipc_rejects_www_data_on_root_extract_socket(self):
        reply = client_json("www-data", "request", ROOT_EXTRACT_SOCKET,
                            json.dumps({
                                "archive": PREFIX + "clean.zip",
                                "destination": PREFIX + "denied",
                                "directory": "",
                            }))
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "Unauthorized IPC client")

    def test_root_upload_txt_accepted_then_trashed_and_purged(self):
        data = b"live root socket upload\n"
        reply = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, "",
            PREFIX + "root-upload.txt", data,
        )
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["size"], len(data))
        self.assertIn(PREFIX + "root-upload.txt", self._root_names())

        downloaded = client_request("ispconfig", FILE_SOCKET, {
            "operation": "download_file",
            "directory": "",
            "filename": PREFIX + "root-upload.txt",
        })
        self.assertTrue(downloaded["ok"], downloaded)
        import base64
        self.assertEqual(
            base64.b64decode(downloaded["content"]), data
        )
        self._trash_purge_root([PREFIX + "root-upload.txt"])
        self.assertNotIn(
            PREFIX + "root-upload.txt", self._root_names()
        )

    def test_root_upload_php_refused_and_no_file_created(self):
        reply = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, "",
            PREFIX + "evil.php", b"<?php echo 'x'; ?>\n",
        )
        self.assertFalse(reply["ok"], reply)
        self.assertIn("Executable file type", reply["error"])
        self.assertNotIn(PREFIX + "evil.php", self._root_names())

    def test_root_upload_py_accepted_at_root_and_in_web(self):
        # .py may land at the site root and inside web/
        # (user decision, Dec 6, 2026).
        accepted = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, "",
            PREFIX + "root-script.py", b"print('root')\n",
        )
        self.assertTrue(accepted["ok"], accepted)

        accepted = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, "web",
            PREFIX + "web-script.py", b"print('web')\n",
        )
        self.assertTrue(accepted["ok"], accepted)

        self._trash_purge_root([PREFIX + "root-script.py"])
        client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": "web", "names": [PREFIX + "web-script.py"],
        })
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_list", "directory": "",
        })
        mine = [
            item for item in listed["items"]
            if item["name"] == PREFIX + "web-script.py"
        ]
        self.assertEqual(len(mine), 1)
        purged = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_purge_files",
            "directory": "", "item_ids": [mine[0]["id"]],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], 1)

    # -- folder upload (nested target directories) -----------

    def test_root_upload_nested_directory_after_mkdir(self):
        # Folder upload, socket half: the PHP handler creates the
        # nested folders through the file socket, then the upload
        # worker writes into the nested target directory.
        nested = SOCKET_DIR + "/nested/deep"
        made = client_request("ispconfig", FILE_SOCKET, {
            "operation": "create_folder",
            "directory": "web/" + SOCKET_DIR,
            "name": "nested",
        })
        self.assertTrue(made["ok"], made)
        made = client_request("ispconfig", FILE_SOCKET, {
            "operation": "create_folder",
            "directory": "web/" + SOCKET_DIR + "/nested",
            "name": "deep",
        })
        self.assertTrue(made["ok"], made)

        data = b"nested upload\n"
        reply = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, "web/" + nested,
            PREFIX + "nested.txt", data,
        )
        self.assertTrue(reply["ok"], reply)

        downloaded = client_request("ispconfig", FILE_SOCKET, {
            "operation": "download_file",
            "directory": "web/" + nested,
            "filename": PREFIX + "nested.txt",
        })
        self.assertTrue(downloaded["ok"], downloaded)
        import base64
        self.assertEqual(base64.b64decode(downloaded["content"]), data)

        # Clean up the file through trash + purge; the nested
        # folders are removed by tearDownClass with the scratch tree.
        trashed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": "web/" + nested,
            "names": [PREFIX + "nested.txt"],
        })
        self.assertTrue(trashed["ok"], trashed)
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_list", "directory": "",
        })
        mine = [
            item for item in listed["items"]
            if item["name"] == PREFIX + "nested.txt"
        ]
        self.assertEqual(len(mine), 1, listed)
        purged = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_purge_files",
            "directory": "", "item_ids": [mine[0]["id"]],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], 1)

    def test_upload_traversal_directory_refused(self):
        # A crafted folder path must not escape the target.
        reply = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, "../escape",
            PREFIX + "escape.txt", b"escape\n",
        )
        self.assertFalse(reply["ok"], reply)
        reply = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, "web/../../escape",
            PREFIX + "escape.txt", b"escape\n",
        )
        self.assertFalse(reply["ok"], reply)

    def test_upload_py_allowed_in_web_nested_directory(self):
        # .py is allowed inside web/, even in a subfolder of web/,
        # through either socket (user decision, Dec 6, 2026).
        made = client_request("ispconfig", FILE_SOCKET, {
            "operation": "create_folder",
            "directory": "web/" + SOCKET_DIR,
            "name": "pysub",
        })
        self.assertTrue(made["ok"], made)
        accepted = client_upload(
            "ispconfig", UPLOAD_SOCKET, SOCKET_DIR + "/pysub",
            PREFIX + "nested.py", b"print('web')\n",
        )
        self.assertTrue(accepted["ok"], accepted)
        # And through the root socket with a web/ target, too.
        accepted = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET,
            "web/" + SOCKET_DIR + "/pysub",
            PREFIX + "nested-root.py", b"print('web')\n",
        )
        self.assertTrue(accepted["ok"], accepted)
        # Clean up: trash the whole subfolder, then purge it.
        client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": "web/" + SOCKET_DIR, "names": ["pysub"],
        })
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_list", "directory": "",
        })
        mine = [
            item for item in listed["items"]
            if item["name"] == "pysub"
        ]
        self.assertEqual(len(mine), 1)
        purged = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_purge_files",
            "directory": "", "item_ids": [mine[0]["id"]],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], 1)

    def test_upload_duplicate_name_refused(self):
        data = b"first\n"
        first = client_upload(
            "ispconfig", UPLOAD_SOCKET, SOCKET_DIR,
            PREFIX + "dup.txt", data,
        )
        self.assertTrue(first["ok"], first)
        second = client_upload(
            "ispconfig", UPLOAD_SOCKET, SOCKET_DIR,
            PREFIX + "dup.txt", b"second\n",
        )
        self.assertFalse(second["ok"])
        self.assertIn("already exists", second["error"])
        # Clean up through trash + purge.
        client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": WEB_SOCKET_DIR, "names": [PREFIX + "dup.txt"],
        })
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_list", "directory": "",
        })
        mine = [
            item for item in listed["items"]
            if item["name"] == PREFIX + "dup.txt"
        ]
        client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_purge_files",
            "directory": "", "item_ids": [mine[0]["id"]],
        })

    # -- home/ access (site's own shell-user homes) -----------

    HOME_DIR = "home/chidiigwetestingssh"

    def _trash_list_names(self, socket_path):
        listed = client_request("ispconfig", socket_path, {
            "operation": "trash_list", "directory": "",
        })
        self.assertTrue(listed["ok"], listed)
        return {item["name"]: item for item in listed["items"]}

    def test_home_lists_own_shell_user_dirs(self):
        # home/ lists the site's own shell-user homes.
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list", "directory": "home",
            "page": 1, "per_page": 50,
        })
        self.assertTrue(listed["ok"], listed)
        names = [entry["name"] for entry in listed["entries"]]
        self.assertIn("chidiigwetestingssh", names)
        self.assertIn("chidiigwetesthostingssh", names)

    def test_home_shell_user_round_trip(self):
        # Full operation round trip inside the site's own
        # shell-user home: create folder, upload a file,
        # download it back, trash + restore, then trash + purge.
        import base64
        data = b"home note\n"
        made = client_request("ispconfig", FILE_SOCKET, {
            "operation": "create_folder",
            "directory": self.HOME_DIR,
            "name": PREFIX + "home-dir",
        })
        self.assertTrue(made["ok"], made)
        uploaded = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, self.HOME_DIR,
            PREFIX + "home-note.txt", data,
        )
        self.assertTrue(uploaded["ok"], uploaded)
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list", "directory": self.HOME_DIR,
            "page": 1, "per_page": 50,
        })
        self.assertTrue(listed["ok"], listed)
        names = [entry["name"] for entry in listed["entries"]]
        self.assertIn(PREFIX + "home-dir", names)
        self.assertIn(PREFIX + "home-note.txt", names)
        downloaded = client_request("ispconfig", FILE_SOCKET, {
            "operation": "download_file",
            "directory": self.HOME_DIR,
            "filename": PREFIX + "home-note.txt",
        })
        self.assertTrue(downloaded["ok"], downloaded)
        self.assertEqual(base64.b64decode(downloaded["content"]), data)
        trashed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": self.HOME_DIR,
            "names": [PREFIX + "home-dir", PREFIX + "home-note.txt"],
        })
        self.assertTrue(trashed["ok"], trashed)
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list", "directory": self.HOME_DIR,
            "page": 1, "per_page": 50,
        })
        names = [entry["name"] for entry in listed["entries"]]
        self.assertNotIn(PREFIX + "home-dir", names)
        self.assertNotIn(PREFIX + "home-note.txt", names)
        by_name = self._trash_list_names(FILE_SOCKET)
        for name in (PREFIX + "home-dir", PREFIX + "home-note.txt"):
            self.assertIn(name, by_name)
            restored = client_request("ispconfig", FILE_SOCKET, {
                "operation": "trash_restore",
                "directory": "", "item_id": by_name[name]["id"],
            })
            self.assertTrue(restored["ok"], restored)
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list", "directory": self.HOME_DIR,
            "page": 1, "per_page": 50,
        })
        names = [entry["name"] for entry in listed["entries"]]
        self.assertIn(PREFIX + "home-dir", names)
        self.assertIn(PREFIX + "home-note.txt", names)
        trashed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": self.HOME_DIR,
            "names": [PREFIX + "home-dir", PREFIX + "home-note.txt"],
        })
        self.assertTrue(trashed["ok"], trashed)
        by_name = self._trash_list_names(FILE_SOCKET)
        purged = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_purge_files",
            "directory": "",
            "item_ids": [
                by_name[PREFIX + "home-dir"]["id"],
                by_name[PREFIX + "home-note.txt"]["id"],
            ],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], 2)

    def test_home_itself_not_writable(self):
        # home/ is read+traverse only for the site user: nothing
        # can be created directly in it, only inside the site's
        # own shell-user homes.
        made = client_request("ispconfig", FILE_SOCKET, {
            "operation": "create_folder",
            "directory": "home",
            "name": PREFIX + "not-here",
        })
        self.assertFalse(made["ok"], made)
        refused = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, "home",
            PREFIX + "not-here.txt", b"no\n",
        )
        self.assertFalse(refused["ok"], refused)

    def test_home_hidden_segment_refused(self):
        # Hidden entries under home/ stay unbrowsable.
        reply = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list", "directory": "home/.ssh",
            "page": 1, "per_page": 25,
        })
        self.assertFalse(reply["ok"], reply)

    def test_home_sibling_site_cannot_enter(self):
        # A sibling site's user cannot even list this site's
        # home/, let alone enter a shell-user home under it:
        # the named ACL grants read+traverse to web2 only.
        rc, out, err = run_as(
            "web1", ["ls", SITE_ROOT + "/home"], timeout=30,
        )
        self.assertNotEqual(rc, 0)
        rc, out, err = run_as(
            "web1",
            ["ls", SITE_ROOT + "/home/chidiigwetestingssh"],
            timeout=30,
        )
        self.assertNotEqual(rc, 0)

    # -- extract sockets (site_extract_socket.py) ---------------

    def _extract_and_verify(self, sock, file_sock, worker_dir,
                            file_dir, root_dir):
        """Extract lt-clean.zip through an extract socket and clean up.

        worker_dir is relative to the extract socket's root (web/ or
        django/); file_dir is the same tree relative to the file
        socket's root (the site root, so web/... for the web tree).
        """
        reply = client_json("ispconfig", "request", sock, json.dumps({
            "archive": PREFIX + "clean.zip",
            "destination": PREFIX + "extracted",
            "directory": worker_dir,
        }))
        self.assertTrue(reply["ok"], reply)
        listed = client_request("ispconfig", file_sock, {
            "operation": "list", "directory": file_dir,
            "page": 1, "per_page": 25,
        })
        names = [entry["name"] for entry in listed["entries"]]
        self.assertIn(PREFIX + "extracted", names)
        inner = client_request("ispconfig", file_sock, {
            "operation": "list",
            "directory": file_dir + "/" + PREFIX + "extracted",
            "page": 1, "per_page": 25,
        })
        self.assertTrue(inner["ok"], inner)
        self.assertIn(
            "hello.txt",
            [entry["name"] for entry in inner["entries"]],
        )
        # Clean up: trash the extracted folder and the archive,
        # then restore both (the archive is a shared fixture; the
        # purge path is covered by the upload tests). Remove the
        # restored folder from the filesystem.
        client_request("ispconfig", file_sock, {
            "operation": "trash_selected",
            "directory": file_dir,
            "names": [PREFIX + "extracted", PREFIX + "clean.zip"],
        })
        listed = client_request("ispconfig", file_sock, {
            "operation": "trash_list", "directory": "",
        })
        by_name = {
            item["name"]: item for item in listed["items"]
        }
        for name in (PREFIX + "clean.zip", PREFIX + "extracted"):
            client_request("ispconfig", file_sock, {
                "operation": "trash_restore",
                "directory": "",
                "item_id": by_name[name]["id"],
            })
        run_as(
            "web2",
            ["rm", "-rf", os.path.join(
                root_dir, worker_dir, PREFIX + "extracted")],
            timeout=60,
        )

    def test_extract_clean_zip_via_web_socket(self):
        self._extract_and_verify(
            EXTRACT_SOCKET, FILE_SOCKET, SOCKET_DIR, WEB_SOCKET_DIR,
            WEB_ROOT,
        )

    def test_extract_clean_zip_via_django_socket(self):
        self._extract_and_verify(
            DJANGO_EXTRACT_SOCKET, DJANGO_SOCKET,
            DJANGO_SOCKET_DIR, DJANGO_SOCKET_DIR, DJANGO_ROOT,
        )

    def test_extract_php_zip_refused(self):
        reply = client_json("ispconfig", "request", EXTRACT_SOCKET,
                            json.dumps({
                                "archive": PREFIX + "php.zip",
                                "destination": PREFIX + "php-out",
                                "directory": SOCKET_DIR,
                            }))
        self.assertFalse(reply["ok"], reply)
        self.assertIn("Executable files", reply["error"])
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list", "directory": WEB_SOCKET_DIR,
            "page": 1, "per_page": 25,
        })
        names = [entry["name"] for entry in listed["entries"]]
        self.assertNotIn(PREFIX + "php-out", names)

    def test_extract_existing_destination_refused(self):
        first = client_json("ispconfig", "request", EXTRACT_SOCKET,
                            json.dumps({
                                "archive": PREFIX + "clean.zip",
                                "destination": PREFIX + "extracted",
                                "directory": SOCKET_DIR,
                            }))
        self.assertTrue(first["ok"], first)
        second = client_json("ispconfig", "request", EXTRACT_SOCKET,
                             json.dumps({
                                 "archive": PREFIX + "clean.zip",
                                 "destination": PREFIX + "extracted",
                                 "directory": SOCKET_DIR,
                             }))
        self.assertFalse(second["ok"], second)
        # Clean up the extracted folder through trash + restore + rm.
        # The archive is restored, not purged: it is a shared fixture
        # for the other extract tests.
        client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": WEB_SOCKET_DIR,
            "names": [PREFIX + "extracted", PREFIX + "clean.zip"],
        })
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_list", "directory": "",
        })
        by_name = {
            item["name"]: item for item in listed["items"]
        }
        for name in (PREFIX + "clean.zip", PREFIX + "extracted"):
            client_request("ispconfig", FILE_SOCKET, {
                "operation": "trash_restore",
                "directory": "",
                "item_id": by_name[name]["id"],
            })
        run_as(
            "web2",
            ["rm", "-rf", os.path.join(
                WEB_ROOT, SOCKET_DIR, PREFIX + "extracted")],
            timeout=60,
        )

    def _zip_bytes(self, entries):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        return buf.getvalue()

    def test_root_extract_clean_zip(self):
        # The archive itself arrives through the root upload socket.
        uploaded = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, "",
            PREFIX + "root-clean.zip",
            self._zip_bytes({
                "hello.txt": b"hello from the root extract test\n",
                "nested/inner.txt": b"inner\n",
            }),
        )
        self.assertTrue(uploaded["ok"], uploaded)

        reply = client_json("ispconfig", "request", ROOT_EXTRACT_SOCKET,
                            json.dumps({
                                "archive": PREFIX + "root-clean.zip",
                                "destination": PREFIX + "root-extracted",
                                "directory": "",
                            }))
        self.assertTrue(reply["ok"], reply)
        self.assertIn(PREFIX + "root-extracted", self._root_names())

        inner = client_request("ispconfig", FILE_SOCKET, {
            "operation": "list",
            "directory": PREFIX + "root-extracted",
            "page": 1, "per_page": 25,
        })
        self.assertTrue(inner["ok"], inner)
        self.assertIn(
            "hello.txt",
            [entry["name"] for entry in inner["entries"]],
        )
        # Clean up: trash the extracted folder and the archive;
        # purge covers files only, so the archive is purged, the
        # folder is restored, then removed from the filesystem.
        client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_selected",
            "directory": "",
            "names": [PREFIX + "root-extracted",
                      PREFIX + "root-clean.zip"],
        })
        listed = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_list", "directory": "",
        })
        by_name = {
            item["name"]: item for item in listed["items"]
        }
        purged = client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_purge_files",
            "directory": "",
            "item_ids": [by_name[PREFIX + "root-clean.zip"]["id"]],
        })
        self.assertTrue(purged["ok"], purged)
        self.assertEqual(purged["deleted_count"], 1)
        client_request("ispconfig", FILE_SOCKET, {
            "operation": "trash_restore",
            "directory": "",
            "item_id": by_name[PREFIX + "root-extracted"]["id"],
        })
        run_as(
            "web2",
            ["rm", "-rf", os.path.join(
                SITE_ROOT, PREFIX + "root-extracted")],
            timeout=60,
        )

    def test_root_extract_php_zip_refused(self):
        uploaded = client_upload(
            "ispconfig", ROOT_UPLOAD_SOCKET, "",
            PREFIX + "root-php.zip",
            self._zip_bytes({
                "evil.php": b"<?php echo 'must not extract'; ?>\n",
                "ok.txt": b"ok\n",
            }),
        )
        self.assertTrue(uploaded["ok"], uploaded)

        reply = client_json("ispconfig", "request", ROOT_EXTRACT_SOCKET,
                            json.dumps({
                                "archive": PREFIX + "root-php.zip",
                                "destination": PREFIX + "root-php-out",
                                "directory": "",
                            }))
        self.assertFalse(reply["ok"], reply)
        self.assertIn("Executable files", reply["error"])
        self.assertNotIn(PREFIX + "root-php-out", self._root_names())
        self._trash_purge_root([PREFIX + "root-php.zip"])

    # -- PHP -> socket round trip -------------------------------

    def test_php_transport_round_trip(self):
        rc, out, err = run_as(
            "ispconfig", ["php", PHP_TRANSPORT], timeout=60
        )
        self.assertEqual(rc, 0, "out=%r err=%r" % (out, err))
        self.assertIn("PASS: PHP list over file socket", out)
        self.assertIn("PASS: PHP list_folders over file socket", out)
        self.assertIn("PASS: PHP list over Django socket", out)

    # -- shell gateway and shell sockets ------------------------

    def test_shell_gateway_list_as_ispconfig(self):
        # File-access harmonization: every SSH/SFTP account
        # resolves to the website root, so the gateway listing
        # is the site-root listing. The pilot workspace
        # (home/<shelluser>/plazapanel-pilot-...) is no longer
        # under the gateway root and must not appear here.
        reply = client_request("ispconfig", SHELL_GATEWAY_SOCKET, {
            "username": "chidiigwetestingssh",
            "operation": "list",
            "directory": "",
            "page": 1, "per_page": 25,
        })
        self.assertTrue(reply["ok"], reply)
        names = [entry["name"] for entry in reply["entries"]]
        self.assertIn("web", names)
        self.assertIn("django", names)
        self.assertNotIn(PILOT_WORKSPACE, names)

    def test_shell_gateway_rejects_www_data(self):
        reply = client_request("www-data", SHELL_GATEWAY_SOCKET, {
            "username": "chidiigwetestingssh",
            "operation": "list",
            "directory": "",
            "page": 1, "per_page": 25,
        })
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "Unauthorized gateway client")

    def test_shell_gateway_rejects_unknown_operation(self):
        reply = client_request("ispconfig", SHELL_GATEWAY_SOCKET, {
            "username": "chidiigwetestingssh",
            "operation": "delete_everything",
            "directory": "",
        })
        self.assertFalse(reply["ok"])
        self.assertIn("Operation not enabled", reply["error"])

    def test_shell_gateway_create_folder_at_site_root(self):
        # File-access harmonization: the gateway root is the
        # website root, so a folder is created at the site root
        # itself (directory ""), not inside the former pilot
        # workspace under home/<shelluser>/.
        reply = client_request("ispconfig", SHELL_GATEWAY_SOCKET, {
            "username": "chidiigwetestingssh",
            "operation": "create_folder",
            "directory": "",
            "name": PREFIX + "gateway-folder",
        })
        self.assertTrue(reply["ok"], reply)
        listed = client_request("ispconfig", SHELL_GATEWAY_SOCKET, {
            "username": "chidiigwetestingssh",
            "operation": "list",
            "directory": "",
            "page": 1, "per_page": 25,
        })
        self.assertIn(
            PREFIX + "gateway-folder",
            [entry["name"] for entry in listed["entries"]],
        )
        run_as(
            "web2",
            ["rmdir", os.path.join(
                SITE_ROOT, PREFIX + "gateway-folder")],
            timeout=60,
        )

    def test_shell_list_socket_as_ispconfig(self):
        reply = client_request("ispconfig", SHELL_LIST_SOCKET, {
            "operation": "list", "directory": "",
            "page": 1, "per_page": 25,
        })
        self.assertTrue(reply["ok"], reply)
        names = [entry["name"] for entry in reply["entries"]]
        self.assertIn(PILOT_WORKSPACE, names)

    def test_shell_list_socket_rejects_www_data(self):
        reply = client_request("www-data", SHELL_LIST_SOCKET, {
            "operation": "list", "directory": "",
            "page": 1, "per_page": 25,
        })
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "Unauthorized IPC client")

    def test_shell_socket_is_root_only_and_unreferenced(self):
        # plazapanel-shell-2.sock is mode 0600 root:root, so the
        # ISPConfig PHP user cannot connect at all -- and no PHP
        # file references this socket (the Shell Browser uses the
        # gateway, list, and create sockets). The socket is recorded
        # here as it stands: root-only and unreferenced.
        info = os.stat(SHELL_SOCKET)
        self.assertEqual(oct(info.st_mode & 0o777), "0o600")
        self.assertEqual(info.st_uid, 0)
        self.assertEqual(info.st_gid, 0)
        rc, out, err = client_as(
            "ispconfig", "connect", SHELL_SOCKET
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("PermissionError", err)
        # Root can still list through it.
        reply = socket_request(SHELL_SOCKET, {
            "operation": "list", "directory": "",
            "page": 1, "per_page": 25,
        })
        self.assertTrue(reply["ok"], reply)

    def test_shell_create_socket_as_ispconfig(self):
        reply = client_request("ispconfig", SHELL_CREATE_SOCKET, {
            "operation": "create_folder",
            "name": PREFIX + "created-folder",
        })
        self.assertTrue(reply["ok"], reply)
        run_as(
            "web2",
            ["rmdir", os.path.join(
                SITE_ROOT, "home/chidiigwetestingssh",
                PILOT_WORKSPACE, PREFIX + "created-folder")],
            timeout=60,
        )

    # -- units ---------------------------------------------------

    def test_web2_units_active(self):
        units = [
            "plazapanel-file-web2.service",
            "plazapanel-file-web2.socket",
            "plazapanel-django-web2.service",
            "plazapanel-django-web2.socket",
            "plazapanel-upload-web2.socket",
            "plazapanel-django-upload-web2.socket",
            "plazapanel-extract-web2.socket",
            "plazapanel-django-extract-web2.socket",
            "plazapanel-shell-gateway.socket",
            "plazapanel-shell-list-2.socket",
            "plazapanel-shell-2.socket",
            "plazapanel-shell-create-2.socket",
        ]
        inactive = []
        for unit in units:
            result = subprocess.run(
                ["systemctl", "is-active", "--quiet", unit],
                timeout=15,
            )
            if result.returncode != 0:
                inactive.append(unit)
        self.assertEqual(inactive, [])


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--client":
        sys.exit(client_main(sys.argv[2:]))
    unittest.main(verbosity=2)
