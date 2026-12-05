#!/usr/bin/env python3
"""PlazaPanel 0.9.35: experimental per-site file operations.

Not a privileged service. Not yet exposed to HTTP or IPC.
Must execute as the site's own non-root Linux user.
"""

import hashlib
import os
import re
import secrets
import stat

MAX_TEXT = 1024 * 1024
MAX_PARTS = 32

NAME = re.compile(r"^[^/\x00]+$")


class FileError(Exception):
    pass


def parts(path):
    if not isinstance(path, str):
        raise FileError("Invalid path")

    if not path or path.startswith("/") or "\\" in path:
        raise FileError("Invalid path")

    result = path.split("/")

    if (
        len(result) > MAX_PARTS
        or any(
            x in ("", ".", "..")
            or not NAME.fullmatch(x)
            for x in result
        )
    ):
        raise FileError("Unsafe path")

    return result


def open_root(root):
    if os.geteuid() == 0:
        raise FileError("Root execution prohibited")

    fd = os.open(
        root,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    )

    info = os.fstat(fd)

    if info.st_uid != os.geteuid():
        # ISPConfig site roots are root-owned; anchor identity on
        # the web/ docroot, owned by this worker's user.
        if info.st_uid != 0:
            os.close(fd)
            raise FileError("Website root ownership mismatch")

        web_fd = os.open(
            "web",
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            dir_fd=fd,
        )

        try:
            web_info = os.fstat(web_fd)
        finally:
            os.close(web_fd)

        if (
            not stat.S_ISDIR(web_info.st_mode)
            or web_info.st_uid != os.geteuid()
            or web_info.st_dev != info.st_dev
        ):
            os.close(fd)
            raise FileError("Website root ownership mismatch")

    return fd


def parent_fd(root_fd, path):
    components = parts(path)
    fd = os.dup(root_fd)

    try:
        for component in components[:-1]:
            next_fd = os.open(
                component,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=fd
            )
            os.close(fd)
            fd = next_fd

        return fd, components[-1]

    except Exception:
        os.close(fd)
        raise


def validate_directory(fd, root_fd=None):
    info = os.fstat(fd)

    if info.st_uid != os.geteuid():
        # The site root itself is ISPConfig-owned (root); every
        # other directory under it must belong to the worker.
        is_site_root = False

        if root_fd is not None:
            root_info = os.fstat(root_fd)
            is_site_root = (
                info.st_dev == root_info.st_dev
                and info.st_ino == root_info.st_ino
                and root_info.st_uid == 0
            )

        if not is_site_root:
            raise FileError("Directory ownership mismatch")

    if not stat.S_ISDIR(info.st_mode):
        raise FileError("Not a directory")


def create_folder(root, path):
    root_fd = open_root(root)

    try:
        fd, name = parent_fd(root_fd, path)

        try:
            validate_directory(fd, root_fd)
            os.mkdir(name, 0o750, dir_fd=fd)
        finally:
            os.close(fd)

    finally:
        os.close(root_fd)


def create_file(root, path):
    root_fd = open_root(root)

    try:
        fd, name = parent_fd(root_fd, path)

        try:
            validate_directory(fd, root_fd)

            new_fd = os.open(
                name,
                os.O_WRONLY | os.O_CREAT |
                os.O_EXCL | os.O_NOFOLLOW,
                0o640,
                dir_fd=fd
            )

            os.close(new_fd)

        finally:
            os.close(fd)

    finally:
        os.close(root_fd)


def read_file(root, path):
    root_fd = open_root(root)

    try:
        fd, name = parent_fd(root_fd, path)

        try:
            validate_directory(fd, root_fd)

            file_fd = os.open(
                name,
                os.O_RDONLY | os.O_NOFOLLOW |
                os.O_NONBLOCK,
                dir_fd=fd
            )

            try:
                info = os.fstat(file_fd)

                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_nlink != 1
                    or info.st_size > MAX_TEXT
                ):
                    raise FileError("File is not editable")

                data = bytearray()

                while len(data) <= MAX_TEXT:
                    chunk = os.read(file_fd, 65536)

                    if not chunk:
                        break

                    data.extend(chunk)

                if len(data) > MAX_TEXT:
                    raise FileError("File too large")

                content = bytes(data)
                text = content.decode("utf-8")

                return {
                    "content": text,
                    "version": hashlib.sha256(content).hexdigest()
                }

            finally:
                os.close(file_fd)

        finally:
            os.close(fd)

    finally:
        os.close(root_fd)


def save_file(root, path, content, expected_version):
    if not isinstance(content, str):
        raise FileError("Invalid content")

    if not isinstance(expected_version, str):
        raise FileError("Missing version")

    data = content.encode("utf-8")

    if len(data) > MAX_TEXT:
        raise FileError("File too large")

    root_fd = open_root(root)

    try:
        fd, name = parent_fd(root_fd, path)

        try:
            validate_directory(fd, root_fd)

            current = read_file(root, path)

            if current["version"] != expected_version:
                raise FileError("File changed since opening")

            info = os.stat(
                name,
                dir_fd=fd,
                follow_symlinks=False
            )

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_nlink != 1
            ):
                raise FileError("Unsafe target")

            temporary = (
                ".plazapanel-" + secrets.token_hex(16)
            )

            temp_fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT |
                os.O_EXCL | os.O_NOFOLLOW,
                stat.S_IMODE(info.st_mode) & 0o660,
                dir_fd=fd
            )

            try:
                with os.fdopen(temp_fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())

                latest = os.stat(
                    name,
                    dir_fd=fd,
                    follow_symlinks=False
                )

                if (
                    latest.st_ino != info.st_ino
                    or latest.st_dev != info.st_dev
                    or latest.st_size != info.st_size
                    or latest.st_mtime_ns != info.st_mtime_ns
                ):
                    raise FileError("File changed during save")

                os.replace(
                    temporary,
                    name,
                    src_dir_fd=fd,
                    dst_dir_fd=fd
                )

                os.fsync(fd)

            finally:
                try:
                    os.unlink(temporary, dir_fd=fd)
                except FileNotFoundError:
                    pass

        finally:
            os.close(fd)

    finally:
        os.close(root_fd)



def rename_entry(root, source, destination):
    """Atomically rename a file or folder without overwriting.

    Linux only. Experimental: a concurrent source-path replacement
    still requires additional protection before web exposure.
    """
    import ctypes
    import errno

    if source == destination:
        raise FileError("Source and destination are identical")

    libc = ctypes.CDLL(None, use_errno=True)

    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise FileError("Atomic rename is unavailable")

    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int

    RENAME_NOREPLACE = 1

    root_fd = open_root(root)

    try:
        src_fd, src_name = parent_fd(root_fd, source)

        try:
            dst_fd, dst_name = parent_fd(root_fd, destination)

            try:
                validate_directory(src_fd, root_fd)
                validate_directory(dst_fd, root_fd)

                info = os.stat(
                    src_name,
                    dir_fd=src_fd,
                    follow_symlinks=False
                )

                if info.st_uid != os.geteuid():
                    raise FileError("Source ownership mismatch")

                if not (
                    stat.S_ISREG(info.st_mode)
                    or stat.S_ISDIR(info.st_mode)
                ):
                    raise FileError("Unsupported source type")

                if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
                    raise FileError("Hardlinked file denied")

                result = renameat2(
                    src_fd,
                    os.fsencode(src_name),
                    dst_fd,
                    os.fsencode(dst_name),
                    RENAME_NOREPLACE
                )

                if result != 0:
                    error = ctypes.get_errno()

                    if error == errno.EEXIST:
                        raise FileError("Destination already exists")

                    if error in (errno.EINVAL, errno.ELOOP):
                        raise FileError("Unsafe folder move")

                    raise OSError(
                        error,
                        os.strerror(error)
                    )

                os.fsync(src_fd)

                if src_fd != dst_fd:
                    os.fsync(dst_fd)

            finally:
                os.close(dst_fd)

        finally:
            os.close(src_fd)

    finally:
        os.close(root_fd)
