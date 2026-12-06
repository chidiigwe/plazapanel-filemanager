"""PlazaPanel pilot: read and save small UTF-8 website text files."""

import base64
import fcntl
import hashlib
import os
import secrets
import stat

from site_rename import site_home_traversable

MAX_BYTES = 256 * 1024
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

EXTENSIONS = {
    ".html", ".htm", ".css", ".js", ".json", ".txt",
    ".md", ".py", ".xml", ".yaml", ".yml", ".svg",
}

BLOCKED_NAMES = {
    ".env", ".htpasswd", "credentials.json",
    "secrets.json", "settings.py", "wp-config.php",
}

BLOCKED_SUFFIXES = (
    ".pem", ".key", ".p12", ".pfx", ".sqlite",
    ".sqlite3", ".db", ".bak", ".sql",
)


def check_name(name):
    if not isinstance(name, str):
        raise ValueError("Invalid filename")

    raw = name.encode("utf-8")

    if (
        not raw or len(raw) > 255
        or name in (".", "..")
        or "/" in name or "\\" in name
        or any(ord(c) < 32 or ord(c) == 127 for c in name)
    ):
        raise ValueError("Invalid filename")

    return name


def editable_name(name):
    check_name(name)

    lower = name.lower()

    if lower in BLOCKED_NAMES or lower.endswith(BLOCKED_SUFFIXES):
        raise ValueError("Protected file type")

    if lower == ".htaccess":
        return name

    if name.startswith("."):
        raise ValueError("Hidden files cannot be edited")

    if os.path.splitext(lower)[1] not in EXTENSIONS:
        raise ValueError("Unsupported editor file type")

    return name


def open_directory(root, directory):
    if not isinstance(directory, str) or len(directory) > 2048:
        raise ValueError("Invalid directory")

    fd = os.open(root, DIR_FLAGS)

    try:
        info = os.fstat(fd)
        uid = os.geteuid()
        device = info.st_dev

        if info.st_uid != uid:
            # ISPConfig site roots are root-owned; anchor identity
            # on the web/ docroot, owned by this worker's user.
            if info.st_uid != 0:
                raise ValueError("Website ownership mismatch")

            web_fd = os.open("web", DIR_FLAGS, dir_fd=fd)

            try:
                web_info = os.fstat(web_fd)
            finally:
                os.close(web_fd)

            if (
                not stat.S_ISDIR(web_info.st_mode)
                or web_info.st_uid != uid
                or web_info.st_dev != device
            ):
                raise ValueError("Website ownership mismatch")

        # A root-owned site root (see the anchor check above) has a
        # root-owned home/ directory; see site_home_traversable.
        root_is_root_owned = info.st_uid == 0

        for index, part in enumerate(
            [] if not directory else directory.split("/")
        ):
            check_name(part)

            if part.startswith("."):
                raise ValueError("Hidden directory access denied")

            child = os.open(part, DIR_FLAGS, dir_fd=fd)
            child_info = os.fstat(child)

            if (
                (child_info.st_uid != uid or child_info.st_dev != device)
                and not site_home_traversable(
                    part, index, root_is_root_owned, child_info, device
                )
            ):
                os.close(child)
                raise ValueError("Unsafe directory")

            os.close(fd)
            fd = child

        return fd

    except BaseException:
        os.close(fd)
        raise


def check_regular(fd, directory_fd):
    info = os.fstat(fd)

    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
        or info.st_dev != os.fstat(directory_fd).st_dev
    ):
        raise ValueError("Unsafe or unsupported file")

    if info.st_size > MAX_BYTES:
        raise ValueError("File is too large for the editor")

    return info


def read_bytes(fd):
    chunks = []
    remaining = MAX_BYTES + 1

    while remaining:
        chunk = os.read(fd, min(65536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)

    data = b"".join(chunks)

    if len(data) > MAX_BYTES:
        raise ValueError("File is too large for the editor")

    data.decode("utf-8")

    if b"\x00" in data:
        raise ValueError("Binary files cannot be edited")

    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_text(root, directory, name):
    editable_name(name)
    dfd = open_directory(root, directory)

    try:
        fd = os.open(name, FILE_FLAGS, dir_fd=dfd)

        try:
            fcntl.flock(fd, fcntl.LOCK_SH)
            info = check_regular(fd, dfd)
            data = read_bytes(fd)

            return {
                "ok": True,
                "name": name,
                "content": data.decode("utf-8"),
                "version": digest(data),
                "inode": info.st_ino,
            }

        finally:
            os.close(fd)

    finally:
        os.close(dfd)


def save_text(root, directory, name, content, version, inode):
    editable_name(name)

    if not isinstance(content, str):
        raise ValueError("Invalid editor content")

    data = content.encode("utf-8")

    if len(data) > MAX_BYTES or b"\x00" in data:
        raise ValueError("Invalid or oversized editor content")

    if (
        not isinstance(version, str)
        or len(version) != 64
        or not isinstance(inode, int)
    ):
        raise ValueError("Invalid file version")

    dfd = open_directory(root, directory)
    temporary = None

    try:
        original = os.open(name, FILE_FLAGS, dir_fd=dfd)

        try:
            fcntl.flock(original, fcntl.LOCK_EX)

            info = check_regular(original, dfd)
            current = read_bytes(original)

            if info.st_ino != inode or digest(current) != version:
                return {
                    "ok": False,
                    "conflict": True,
                    "error": "File changed since it was opened. Reload before saving.",
                }

            temporary = ".pp-edit-" + secrets.token_hex(16)

            new_fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=dfd,
            )

            try:
                os.fchmod(new_fd, stat.S_IMODE(info.st_mode))

                # Preserve extended attributes, including POSIX ACLs.
                # Fail closed if an attribute cannot be preserved.
                for attribute in os.listxattr(original):
                    value = os.getxattr(original, attribute)
                    os.setxattr(new_fd, attribute, value)

                with os.fdopen(new_fd, "wb", closefd=False) as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(new_fd)

            finally:
                os.close(new_fd)

            # Check the path still points to the file we opened.
            latest = os.stat(
                name, dir_fd=dfd, follow_symlinks=False
            )

            if (
                latest.st_ino != info.st_ino
                or latest.st_mtime_ns != info.st_mtime_ns
                or latest.st_size != info.st_size
            ):
                raise ValueError("File changed during save")

            os.replace(temporary, name, src_dir_fd=dfd, dst_dir_fd=dfd)
            temporary = None
            os.fsync(dfd)

            updated = os.stat(
                name, dir_fd=dfd, follow_symlinks=False
            )

            return {
                "ok": True,
                "version": digest(data),
                "inode": updated.st_ino,
            }

        finally:
            os.close(original)

    finally:
        if temporary is not None:
            try:
                os.unlink(temporary, dir_fd=dfd)
            except FileNotFoundError:
                pass

        os.close(dfd)
