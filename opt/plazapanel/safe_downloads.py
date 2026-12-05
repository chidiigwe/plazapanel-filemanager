#!/usr/bin/env python3
"""PlazaPanel 0.9.35.5: bounded file download engine.

Offline library only. Not connected to HTTP or Unix sockets.
Must execute under the website's unprivileged Linux identity.
"""

import os
import stat

from safe_mutations import (
    FileError,
    open_root,
    parent_fd,
    validate_directory,
)

MAX_DOWNLOAD = 20 * 1024 * 1024


def read_download(root, path):
    """Read a regular site-owned file without following symlinks."""

    root_fd = open_root(root)

    try:
        parent, name = parent_fd(root_fd, path)

        try:
            validate_directory(parent)

            fd = os.open(
                name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=parent,
            )

            try:
                info = os.fstat(fd)

                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_nlink != 1
                    or info.st_size > MAX_DOWNLOAD
                ):
                    raise FileError("File cannot be downloaded")

                chunks = []
                total = 0

                while True:
                    chunk = os.read(fd, 65536)

                    if not chunk:
                        break

                    total += len(chunk)

                    if total > MAX_DOWNLOAD:
                        raise FileError("Download size exceeded")

                    chunks.append(chunk)

                return b"".join(chunks)

            finally:
                os.close(fd)

        finally:
            os.close(parent)

    finally:
        os.close(root_fd)
