#!/usr/bin/env python3
"""PlazaPanel 0.9.37: unprivileged site socket for SSH/SFTP accounts.

Serves the Shell Browser through the system-wide gateway,
rooted at the website root shared with the File Manager.
File operations are the same shared modules the File Manager
socket uses; upload and extraction keep their own sockets,
rooted at web/ and django/.
"""

import json
import os
import socket
import stat
import subprocess
import sys

from plazapanel_ipc_auth import reject, verify_peer

WORKER = "/opt/plazapanel/file_worker_shell.py"
MAX_REQUEST = 2 * 1024 * 1024


def reply(conn, data):
    conn.sendall(
        (json.dumps(data, ensure_ascii=True) + "\n").encode()
    )


def serve(conn, root):
    conn.settimeout(30)

    try:
        request = bytearray()

        while len(request) <= MAX_REQUEST:
            chunk = conn.recv(1)
            if not chunk:
                break
            if chunk == b"\n":
                break
            request.extend(chunk)

        if len(request) > MAX_REQUEST:
            raise ValueError("Request too large")

        data = json.loads(request.decode("utf-8"))

        if not isinstance(data, dict):
            raise ValueError("Invalid request")

        allowed = {"operation", "directory", "page", "per_page", "names", "destination", "filename", "item_id", "item_ids", "name", "old_name", "new_name", "content", "version", "inode"}
        if not {"operation", "directory"}.issubset(data):
            raise ValueError("Missing request fields")
        if not set(data).issubset(allowed):
            raise ValueError("Invalid request fields")


        # Reserved internal Trash directory.
        # Ordinary file commands must never access this namespace.
        reserved = ".plazapanel-trash"

        for field in ("directory", "destination"):
            value = data.get(field)
            if isinstance(value, str) and reserved in value.split("/"):
                raise ValueError("Reserved File Manager path")

        for field in ("name", "old_name", "new_name", "filename"):
            if data.get(field) == reserved:
                raise ValueError("Reserved File Manager name")

        names = data.get("names")
        if isinstance(names, list) and reserved in names:
            raise ValueError("Reserved File Manager selection")

        if data["operation"] in ("copy_selected", "move_selected"):
            from site_transfer import transfer

            if set(data) != {
                "operation", "directory", "destination", "names"
            }:
                raise ValueError("Invalid transfer request")

            reply(conn, transfer(
                root,
                data["directory"],
                data["destination"],
                data["names"],
                data["operation"],
            ))
            return

        if data["operation"] == "zip_selected":
            from selection_zip import create_selection_zip

            if set(data) != {"operation", "directory", "names", "destination"}:
                raise ValueError("Invalid ZIP request")

            result = create_selection_zip(
                root, data["directory"],
                data["names"], data["destination"]
            )

            reply(conn, {"ok": True, "archive": result})
            return

        if data["operation"] == "trash_purge_files":
            from site_trash_shell import purge_trash_files

            if set(data) != {"operation", "directory", "item_ids"}:
                raise ValueError("Invalid permanent-delete request")

            if data["directory"] != "":
                raise ValueError("Invalid trash root")

            reply(conn, purge_trash_files(root, data["item_ids"]))
            return

        if data["operation"] == "create_file":
            from site_create_file import create_file

            if set(data) != {"operation", "directory", "name"}:
                raise ValueError("Invalid create-file request")

            reply(
                conn,
                create_file(
                    root,
                    data["directory"],
                    data["name"]
                )
            )
            return

        if data["operation"] == "create_folder":
            from site_mkdir import create_folder

            if set(data) != {"operation", "directory", "name"}:
                raise ValueError("Invalid create-folder request")

            reply(
                conn,
                create_folder(root, data["directory"], data["name"])
            )
            return

        if data["operation"] == "edit_read":
            from site_edit import read_text

            if set(data) != {"operation", "directory", "name"}:
                raise ValueError("Invalid editor read request")

            reply(conn, read_text(
                root, data["directory"], data["name"]
            ))
            return

        if data["operation"] == "edit_save":
            from site_edit import save_text

            if set(data) != {
                "operation", "directory", "name",
                "content", "version", "inode"
            }:
                raise ValueError("Invalid editor save request")

            if type(data["inode"]) is not int:
                raise ValueError("Invalid editor inode")

            reply(conn, save_text(
                root,
                data["directory"],
                data["name"],
                data["content"],
                data["version"],
                data["inode"]
            ))
            return

        if data["operation"] == "rename_item":
            from site_rename import rename_item

            if set(data) != {
                "operation", "directory", "old_name", "new_name"
            }:
                raise ValueError("Invalid rename request")

            reply(
                conn,
                rename_item(
                    root,
                    data["directory"],
                    data["old_name"],
                    data["new_name"]
                )
            )
            return

        if data["operation"] == "trash_list":
            from site_trash_shell import list_trash

            if set(data) != {"operation", "directory"}:
                raise ValueError("Invalid trash listing request")

            reply(conn, list_trash(root))
            return

        if data["operation"] == "trash_restore":
            from site_trash_shell import restore_from_trash

            if set(data) != {"operation", "directory", "item_id"}:
                raise ValueError("Invalid restore request")

            reply(conn, restore_from_trash(root, data["item_id"]))
            return

        if data["operation"] == "trash_selected":
            from site_trash_shell import move_to_trash

            if set(data) != {"operation", "directory", "names"}:
                raise ValueError("Invalid trash request")

            result = move_to_trash(
                root, data["directory"], data["names"]
            )
            reply(conn, result)
            return

        if data["operation"] == "download_file":
            from site_download import read_site_download

            if set(data) != {"operation", "directory", "filename"}:
                raise ValueError("Invalid download request")

            result = read_site_download(
                root, data["directory"], data["filename"]
            )
            reply(conn, result)
            return


        if data["operation"] == "list_folders":
            import os
            import stat
            from site_rename import open_target_directory

            if set(data) != {
                "operation", "directory", "page"
            }:
                raise ValueError("Invalid folder-list request")

            page = data["page"]
            if type(page) is not int or not 1 <= page <= 100:
                raise ValueError("Invalid folder page")

            fd = open_target_directory(root, data["directory"])

            try:
                directory_stat = os.fstat(fd)
                folders = []

                with os.scandir(fd) as iterator:
                    for entry in iterator:
                        if len(folders) >= 10000:
                            raise ValueError("Too many folders")

                        info = entry.stat(follow_symlinks=False)

                        if (
                            stat.S_ISDIR(info.st_mode)
                            and info.st_uid == os.geteuid()
                            and info.st_dev == directory_stat.st_dev
                            and entry.name not in (".", "..")
                        ):
                            folders.append(entry.name)

                folders.sort(key=lambda x: (x.casefold(), x))

                start = (page - 1) * 100
                reply(conn, {
                    "ok": True,
                    "folders": folders[start:start + 100],
                    "page": page,
                    "has_next": len(folders) > start + 100
                })
            finally:
                os.close(fd)

            return

        if data["operation"] != "list":
            print(
                "PlazaPanel rejected operation:",
                repr(data["operation"]),
                file=sys.stderr,
                flush=True
            )
            raise ValueError("Operation denied")

        directory = data["directory"]

        if not isinstance(directory, str):
            raise ValueError("Invalid directory")

        if len(directory) > 2048:
            raise ValueError("Directory too long")

        page = data.get("page", 1)
        per_page = data.get("per_page", 50)

        if type(page) is not int or page < 1:
            raise ValueError("Invalid page")

        if type(per_page) is not int or per_page not in (25, 50, 100):
            raise ValueError("Invalid page size")

        result = subprocess.run(
            ["/usr/bin/python3", WORKER, root, directory,
             str(page), str(per_page)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=False,
        )

        if len(result.stdout) > 1048576:
            raise ValueError("Response too large")

        response = json.loads(result.stdout)

        if not isinstance(response, dict):
            raise ValueError("Invalid response")

        reply(conn, response)

    except (
        OSError, ValueError, UnicodeError,
        subprocess.TimeoutExpired
    ) as exc:
        print(
            "PlazaPanel File Manager error:",
            type(exc).__name__,
            str(exc),
            file=sys.stderr,
            flush=True
        )
        reply(conn, {"ok": False, "error": "Request denied"})


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: site_socket.py SITE_ROOT")

    if os.geteuid() == 0:
        sys.exit("Refusing root execution")

    root = sys.argv[1]

    if not os.path.isabs(root):
        sys.exit("Invalid root")

    info = os.stat(root, follow_symlinks=False)

    if (
        not stat.S_ISDIR(info.st_mode)
        or (info.st_uid != os.geteuid() and info.st_uid != 0)
    ):
        sys.exit("Website ownership mismatch")

    if info.st_uid == 0:
        # ISPConfig site roots are root-owned; anchor identity on
        # the web/ docroot, which must belong to this worker's user.
        try:
            web_info = os.stat(
                os.path.join(root, "web"), follow_symlinks=False
            )
        except OSError:
            sys.exit("Website ownership mismatch")

        if (
            not stat.S_ISDIR(web_info.st_mode)
            or web_info.st_uid != os.geteuid()
            or web_info.st_dev != info.st_dev
        ):
            sys.exit("Website ownership mismatch")

    # systemd passes the listening socket as file descriptor 3.
    if int(os.environ.get("LISTEN_FDS", "0")) != 1:
        sys.exit("Socket activation required")

    if int(os.environ.get("LISTEN_PID", "0")) != os.getpid():
        sys.exit("Invalid socket activation")

    listener = socket.socket(fileno=3)

    while True:
        conn, _ = listener.accept()

        with conn:
            if not verify_peer(conn):
                reject(conn)
                continue
            serve(conn, root)


if __name__ == "__main__":
    main()
