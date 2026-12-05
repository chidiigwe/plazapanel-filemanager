#!/usr/bin/env python3
"""PlazaPanel read-only, paginated filesystem worker."""

import json
import os
import stat
import sys

MAX_ENTRIES = 50000
PAGE_SIZES = (25, 50, 100)


def respond(data):
    print(json.dumps(data, ensure_ascii=True))


def fail(message):
    respond({"ok": False, "error": message})
    sys.exit(1)


def main():
    if len(sys.argv) not in (2, 3, 4, 5):
        fail("Usage: file_worker.py ROOT [DIR] [PAGE] [PER_PAGE]")

    root = sys.argv[1]
    relative = sys.argv[2] if len(sys.argv) >= 3 else ""

    try:
        page = int(sys.argv[3]) if len(sys.argv) >= 4 else 1
        per_page = int(sys.argv[4]) if len(sys.argv) >= 5 else 50
    except ValueError:
        fail("Invalid pagination parameters.")

    if page < 1 or per_page not in PAGE_SIZES:
        fail("Invalid pagination parameters.")

    if not os.path.isabs(root):
        fail("Site root must be absolute.")

    if len(relative) > 2048:
        fail("Invalid directory.")

    parts = [] if not relative else relative.split("/")

    for part in parts:
        if part in ("", ".", "..") or "\\" in part or "\x00" in part:
            fail("Invalid path component.")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = None

    try:
        fd = os.open(root, flags)

        if os.fstat(fd).st_uid != os.geteuid():
            fail("Site ownership does not match worker identity.")

        for part in parts:
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd

        entries = []

        for name in os.listdir(fd):
            if name == ".plazapanel-trash":
                continue
            if name in (".", ".."):
                continue

            try:
                info = os.stat(
                    name,
                    dir_fd=fd,
                    follow_symlinks=False,
                )
            except OSError:
                continue

            if stat.S_ISLNK(info.st_mode):
                continue

            if stat.S_ISDIR(info.st_mode):
                kind = "directory"
            elif stat.S_ISREG(info.st_mode):
                kind = "file"
            else:
                continue

            entries.append({
                "name": name,
                "type": kind,
                "size": info.st_size if kind == "file" else None,
            })

            if len(entries) > MAX_ENTRIES:
                fail("Directory exceeds safe listing limit.")

        entries.sort(
            key=lambda item: (
                item["type"] != "directory",
                item["name"].casefold(),
                item["name"],
            )
        )

        total = len(entries)
        total_pages = max(1, (total + per_page - 1) // per_page)

        if page > total_pages:
            fail("Page is outside the directory listing.")

        start = (page - 1) * per_page

        respond({
            "ok": True,
            "directory": "/" + "/".join(parts),
            "entries": entries[start:start + per_page],
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
            "has_previous": page > 1,
            "has_next": page < total_pages,
            "truncated": False,
        })

    except OSError:
        fail("Directory cannot be accessed by this website user.")

    finally:
        if fd is not None:
            os.close(fd)


if __name__ == "__main__":
    main()
