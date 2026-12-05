#!/usr/bin/env python3
"""Read-only, per-account PlazaPanel directory listing service."""

import json
import os
import socket
import stat
import sys

from plazapanel_ipc_auth import verify_peer

FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
ROOT = sys.argv[1]

def listing(directory, page, per_page):
    if not isinstance(directory, str) or len(directory) > 2048:
        raise ValueError("Invalid directory")
    if type(page) is not int or not 1 <= page <= 10000:
        raise ValueError("Invalid page")
    if type(per_page) is not int or per_page not in (25, 50, 100):
        raise ValueError("Invalid page size")

    parts = [] if directory == "" else directory.split("/")
    if len(parts) > 32:
        raise ValueError("Path too deep")

    for p in parts:
        if (not p or p.startswith(".") or len(os.fsencode(p)) > 255
                or "/" in p or "\\" in p or "\x00" in p
                or any(ord(c) < 32 for c in p)):
            raise ValueError("Invalid path")

    fd = os.open(ROOT, FLAGS)
    try:
        info = os.fstat(fd)
        uid, dev = os.geteuid(), info.st_dev
        if info.st_uid != uid:
            raise ValueError("Root ownership mismatch")

        for part in parts:
            next_fd = os.open(part, FLAGS, dir_fd=fd)
            next_info = os.fstat(next_fd)
            if next_info.st_uid != uid or next_info.st_dev != dev:
                os.close(next_fd)
                raise ValueError("Directory boundary denied")
            os.close(fd)
            fd = next_fd

        entries = []
        with os.scandir(fd) as iterator:
            for entry in iterator:
                if entry.name.startswith("."):
                    continue
                info = entry.stat(follow_symlinks=False)
                if info.st_uid != uid or info.st_dev != dev:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    kind = "directory"
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    kind = "file"
                else:
                    continue
                entries.append({
                    "name": entry.name,
                    "type": kind,
                    "size": info.st_size if kind == "file" else None
                })
                if len(entries) > 10000:
                    raise ValueError("Directory too large")

        entries.sort(key=lambda e: (
            e["type"] != "directory",
            e["name"].casefold(),
            e["name"]
        ))
        total = len(entries)
        start = (page - 1) * per_page
        return {
            "ok": True,
            "directory": "/" + directory,
            "entries": entries[start:start + per_page],
            "page": page,
            "total": total,
            "per_page": per_page
        }
    finally:
        os.close(fd)

def handle(conn):
    conn.settimeout(10)
    raw = bytearray()
    while len(raw) <= 4096:
        part = conn.recv(1)
        if not part or part == b"\n":
            break
        raw.extend(part)

    if len(raw) > 4096:
        raise ValueError("Request too large")

    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or set(data) != {
        "operation", "directory", "page", "per_page"
    } or data["operation"] != "list":
        raise ValueError("Unsupported request")

    return listing(data["directory"], data["page"], data["per_page"])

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
        except (OSError, ValueError, UnicodeError, TypeError,
                json.JSONDecodeError):
            result = {"ok": False, "error": "Request denied"}
        try:
            conn.sendall((json.dumps(result) + "\n").encode("utf-8"))
        except OSError:
            pass
