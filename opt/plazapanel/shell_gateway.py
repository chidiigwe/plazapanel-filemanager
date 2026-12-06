#!/usr/bin/env python3
"""PlazaPanel SSH gateway: one site root per website.

Every SSH/SFTP account resolves to the website root shared
with the File Manager (``/var/www/clients/clientN/webN``), so
the Shell Browser and the File Manager show the same files.
The former pilot scoping (a single pilot username and a pilot
workspace directory) was dead code -- ``in_pilot_workspace()``
was defined but never called, and the listing page already
offered writes to every authorized account -- so it is removed
rather than wired in: authorization is ISPConfig record-level
authorization for the selected account, plus the gateway's
per-request validation and the worker's filesystem checks.
Uploads and extractions keep their own sockets, rooted at
web/ and django/, exactly as the File Manager uses them.
"""

import json
import os
import socket
import subprocess
import sys

from plazapanel_ipc_auth import ALLOWED_PEER_UIDS
from shell_account_identity import resolve_site_root

MAX_REQUEST = 2 * 1024 * 1024
MAX_RESPONSE = 12 * 1024 * 1024

READ_ONLY = {"list"}

# Operations the gateway runs for any authorized SSH/SFTP
# account, in the account's website root. Upload and extract
# are not JSON operations: the PHP layer talks to the
# per-website upload/extract sockets directly, as the
# File Manager does.
ACCOUNT_OPERATIONS = {
    "create_folder",
    "create_file",
    "edit_read",
    "edit_save",
    "rename_item",
    "copy_selected",
    "move_selected",
    "zip_selected",
    "trash_selected",
    "trash_list",
    "trash_restore",
    "trash_purge_files",
    "download_file",
    "list_folders",
}


def send_json(conn, data):
    payload = json.dumps(data, ensure_ascii=True) + "\n"
    try:
        conn.sendall(payload.encode("utf-8"))
    except (BrokenPipeError, ConnectionResetError):
        # The client disconnected before reading the response.
        # Do not terminate the system-wide gateway.
        pass


def read_line(conn, limit):
    data = bytearray()

    while len(data) <= limit:
        part = conn.recv(min(65536, limit + 1 - len(data)))

        if not part:
            break

        data.extend(part)

        if b"\n" in data:
            break

    if (
        len(data) > limit
        or data.count(b"\n") != 1
        or not data.endswith(b"\n")
    ):
        raise ValueError("Invalid request framing")

    return bytes(data[:-1])


def validate_account_request(request):
    """Validate filesystem requests for an existing Unix account."""
    operation = request.get("operation")

    schemas = {
        "create_folder": {"directory", "name"},
        "create_file": {"directory", "name"},
        "edit_read": {"directory", "name"},
        "edit_save": {
            "directory", "name", "content", "version", "inode"
        },
        "rename_item": {
            "directory", "old_name", "new_name"
        },
        "copy_selected": {
            "directory", "destination", "names"
        },
        "move_selected": {
            "directory", "destination", "names"
        },
        "zip_selected": {
            "directory", "destination", "names"
        },
        "trash_selected": {"directory", "names"},
        "trash_list": {"directory"},
        "trash_restore": {"directory", "item_id"},
        "trash_purge_files": {"directory", "item_ids"},
        "download_file": {"directory", "filename"},
        "list_folders": {"directory", "page"},
    }

    if operation not in schemas:
        raise ValueError("Operation not enabled")

    expected = {"username", "operation"} | schemas[operation]
    if set(request) != expected:
        raise ValueError("Invalid operation fields")

    def directory(value):
        if not isinstance(value, str) or len(value) > 2048:
            raise ValueError("Invalid directory")

        if value == "":
            return

        components = value.split("/")

        if len(components) > 32:
            raise ValueError("Directory too deep")

        for part in components:
            if (
                part in ("", ".", "..", ".ssh", ".plazapanel-trash")
                or len(part) > 255
                or "\\\\" in part
                or "\\x00" in part
            ):
                raise ValueError("Invalid directory component")

    def filename(value):
        if (
            not isinstance(value, str)
            or not 1 <= len(value) <= 255
            or value in (
                ".", "..", ".ssh", ".plazapanel-trash"
            )
            or "/" in value
            or "\\\\" in value
            or "\\x00" in value
        ):
            raise ValueError("Invalid item name")

    directory(request.get("directory"))

    if operation in ("copy_selected", "move_selected"):
        directory(request["destination"])

    for key in ("name", "filename", "old_name", "new_name"):
        if key in request:
            filename(request[key])

    if "names" in request:
        names = request["names"]

        if (
            not isinstance(names, list)
            or not 1 <= len(names) <= 50
        ):
            raise ValueError("Invalid selection")

        for name in names:
            filename(name)

        if len(set(names)) != len(names):
            raise ValueError("Duplicate selection")

    if operation == "zip_selected":
        archive = request["destination"]
        filename(archive)

        if (
            not archive.endswith(".zip")
            or archive.startswith(".")
        ):
            raise ValueError("Invalid ZIP name")

    if operation == "edit_save":
        if (
            not isinstance(request["content"], str)
            or len(request["content"].encode("utf-8")) > 512 * 1024
            or not isinstance(request["version"], str)
            or type(request["inode"]) is not int
        ):
            raise ValueError("Invalid editor content")

    if operation == "list_folders":
        page = request["page"]
        if type(page) is not int or not 1 <= page <= 100:
            raise ValueError("Invalid page")

    if operation in ("trash_restore", "trash_purge_files"):
        # Trash item ids are 32 lowercase hex characters
        # (see site_trash_shell.valid_id); the worker
        # re-validates them before touching the trash.
        if operation == "trash_restore":
            item_ids = [request["item_id"]]
        else:
            item_ids = request["item_ids"]

        if (
            not isinstance(item_ids, list)
            or not 1 <= len(item_ids) <= 50
            or any(
                not isinstance(item_id, str)
                or len(item_id) != 32
                or any(
                    c not in "0123456789abcdef"
                    for c in item_id
                )
                for item_id in item_ids
            )
            or len(set(item_ids)) != len(item_ids)
        ):
            raise ValueError("Invalid trash item")


def run_worker(account, request):
    command = [
        "/usr/bin/python3",
        "/opt/plazapanel/shell_operation_worker.py",
        account["site_root"],
    ]

    encoded = (
        json.dumps(request, ensure_ascii=True) + "\n"
    ).encode("utf-8")

    result = subprocess.run(
        command,
        input=encoded,
        capture_output=True,
        timeout=40,
        check=False,
        user=account["uid"],
        group=account["gid"],
        extra_groups=[],
    )

    if len(result.stdout) > MAX_RESPONSE:
        raise ValueError("Response too large")

    try:
        response = json.loads(result.stdout)
    except (ValueError, UnicodeError):
        raise RuntimeError(
            "Worker returned invalid response"
        )

    if not isinstance(response, dict):
        raise RuntimeError("Invalid worker response")

    return response


def handle(conn):
    conn.settimeout(45)

    import struct
    credentials = conn.getsockopt(
        socket.SOL_SOCKET, socket.SO_PEERCRED, 12
    )
    peer_pid, peer_uid, peer_gid = struct.unpack(
        "3i", credentials
    )

    if peer_uid not in ALLOWED_PEER_UIDS:
        send_json(conn, {
            "ok": False,
            "error": "Unauthorized gateway client"
        })
        return

    try:
        data = json.loads(
            read_line(conn, MAX_REQUEST).decode("utf-8")
        )

        if not isinstance(data, dict):
            raise ValueError("Invalid request")

        username = data.get("username")
        operation = data.get("operation")

        if operation not in READ_ONLY | ACCOUNT_OPERATIONS:
            raise ValueError("Operation not enabled")

        if operation == "list":
            if set(data) != {
                "username",
                "operation",
                "directory",
                "page",
                "per_page",
            }:
                raise ValueError("Invalid listing request")
        else:
            validate_account_request(data)

        account = resolve_site_root(username)

        worker_request = {
            key: value
            for key, value in data.items()
            if key != "username"
        }

        response = run_worker(
            account,
            worker_request,
        )

        send_json(conn, response)

    except (
        ValueError,
        KeyError,
        OSError,
        RuntimeError,
        TypeError,
        UnicodeError,
        subprocess.TimeoutExpired,
    ) as exc:
        send_json(
            conn,
            {
                "ok": False,
                "error": str(exc),
            },
        )


def main():
    if (
        os.geteuid() != 0
        or int(os.environ.get("LISTEN_FDS", "0")) != 1
    ):
        sys.exit(
            "Requires root and systemd socket activation"
        )

    listener = socket.socket(fileno=3)

    while True:
        conn, _ = listener.accept()

        with conn:
            handle(conn)


if __name__ == "__main__":
    main()
