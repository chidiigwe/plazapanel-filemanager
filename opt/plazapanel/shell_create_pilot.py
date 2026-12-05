#!/usr/bin/env python3
"""Restricted create-folder service for PlazaPanel's SSH pilot."""

import json
import os
import re
import socket
import stat
import sys

from plazapanel_ipc_auth import verify_peer

ROOT = sys.argv[1]
TEST_FOLDER = "plazapanel-pilot-949bd70e20"
FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

def handle(conn):
    conn.settimeout(10)
    data = bytearray()

    while len(data) <= 4096:
        part = conn.recv(1)
        if not part or part == b"\n":
            break
        data.extend(part)

    if len(data) > 4096:
        raise ValueError("Request too large")

    request = json.loads(data.decode("utf-8"))

    if not isinstance(request, dict):
        raise ValueError("Invalid request")

    if set(request) != {"operation", "name"}:
        raise ValueError("Invalid fields")

    if request["operation"] != "create_folder":
        raise ValueError("Unsupported operation")

    name = request["name"]

    if not isinstance(name, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name
    ):
        raise ValueError("Invalid folder name")

    root_fd = os.open(ROOT, FLAGS)
    try:
        root_stat = os.fstat(root_fd)
        if root_stat.st_uid != os.geteuid():
            raise ValueError("Invalid home ownership")

        test_fd = os.open(TEST_FOLDER, FLAGS, dir_fd=root_fd)
        try:
            info = os.fstat(test_fd)

            if (
                info.st_uid != os.geteuid()
                or info.st_dev != root_stat.st_dev
                or not stat.S_ISDIR(info.st_mode)
            ):
                raise ValueError("Unsafe test directory")

            os.mkdir(name, mode=0o700, dir_fd=test_fd)

            return {"ok": True, "name": name}
        finally:
            os.close(test_fd)
    finally:
        os.close(root_fd)

listener = socket.socket(fileno=3)

while True:
    conn, _ = listener.accept()
    with conn:
        if not verify_peer(conn):
            try:
                conn.sendall(
                    b'{"ok": false, "error": "Unauthorized IPC client"}\n'
                )
            except OSError:
                pass
            continue
        try:
            result = handle(conn)
        except (OSError, ValueError, TypeError, UnicodeError):
            result = {"ok": False, "error": "Request rejected"}

        try:
            conn.sendall(
                (json.dumps(result) + "\n").encode("utf-8")
            )
        except OSError:
            pass
