"""Website-owned, non-overwriting file and folder rename."""

import ctypes
import errno
import os
import stat

from upload_policy import blocked_extension

DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
RENAME_NOREPLACE = 1

libc = ctypes.CDLL(None, use_errno=True)

libc.renameat2.argtypes = [
    ctypes.c_int, ctypes.c_char_p,
    ctypes.c_int, ctypes.c_char_p,
    ctypes.c_uint
]
libc.renameat2.restype = ctypes.c_int


def valid_name(value):
    if not isinstance(value, str):
        raise ValueError("Invalid filename")

    encoded = value.encode("utf-8")

    if (
        not encoded
        or len(encoded) > 255
        or value in (".", "..")
        or "/" in value
        or "\\" in value
        or "\x00" in value
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise ValueError("Invalid filename")

    return value


def site_home_traversable(part, index, root_is_root_owned, info, device):
    """True when a path component may be traversed although it is not
    owned by the website user: the site's own home/ directory.

    ISPConfig site roots are root-owned, and the home/ directory
    under a site root is root-owned by design -- the shell-user
    homes (home/<shelluser>/) live under it and are owned by the
    website user. The first component may therefore be root-owned
    only when it is exactly 'home', only when the walk started at
    a root-owned site root, and only on the same filesystem. home/
    itself is not writable by the site user (root-owned, read and
    traverse only), so nothing can be created directly in home/;
    every deeper component and every item must still be owned by
    the website user.
    """
    return (
        root_is_root_owned
        and index == 0
        and part == "home"
        and info.st_uid == 0
        and info.st_dev == device
    )


def open_target_directory(root, directory):
    if not isinstance(directory, str) or len(directory) > 2048:
        raise ValueError("Invalid directory")

    fd = os.open(root, DIR)

    try:
        initial = os.fstat(fd)
        uid = os.geteuid()
        device = initial.st_dev
        info = initial

        if info.st_uid != uid:
            # ISPConfig site roots are root-owned; anchor identity
            # on the web/ docroot, owned by this worker's user.
            if info.st_uid != 0:
                raise ValueError("Website ownership mismatch")

            web_fd = os.open("web", DIR, dir_fd=fd)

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

        parts = [] if directory == "" else directory.split("/")

        # A root-owned site root (see the anchor check above) has a
        # root-owned home/ directory; see site_home_traversable.
        root_is_root_owned = initial.st_uid == 0

        for index, part in enumerate(parts):
            valid_name(part)

            child = os.open(part, DIR, dir_fd=fd)
            info = os.fstat(child)

            if (
                (info.st_uid != uid or info.st_dev != device)
                and not site_home_traversable(
                    part, index, root_is_root_owned, info, device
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


def rename_item(root, directory, old_name, new_name):
    valid_name(old_name)
    valid_name(new_name)

    # Renaming must not introduce a PHP-family executable where
    # none was: create/edit already forbid .php, and a rename
    # would otherwise bypass that. Other script extensions stay
    # allowed here: .py files already live under some web/ trees.
    if (
        blocked_extension(new_name, public_web=False) is not None
        and blocked_extension(old_name, public_web=False) is None
    ):
        raise ValueError("Executable file type is not allowed.")

    if old_name == new_name:
        return {
            "ok": False,
            "error": "The new name is the same as the old name."
        }

    fd = open_target_directory(root, directory)

    try:
        info = os.stat(
            old_name,
            dir_fd=fd,
            follow_symlinks=False
        )

        if info.st_uid != os.geteuid():
            raise ValueError("Item ownership mismatch")

        if not (
            stat.S_ISREG(info.st_mode)
            or stat.S_ISDIR(info.st_mode)
        ):
            raise ValueError("Unsupported item type")

        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            raise ValueError("Hard-linked files cannot be renamed")

        if info.st_dev != os.fstat(fd).st_dev:
            raise ValueError("Cross-filesystem rename denied")

        result = libc.renameat2(
            fd,
            os.fsencode(old_name),
            fd,
            os.fsencode(new_name),
            RENAME_NOREPLACE
        )

        if result != 0:
            code = ctypes.get_errno()

            if code == errno.EEXIST:
                return {
                    "ok": False,
                    "error": "A file or folder with the new name already exists."
                }

            raise OSError(code, os.strerror(code))

        return {
            "ok": True,
            "old_name": old_name,
            "new_name": new_name,
            "directory": directory
        }

    finally:
        os.close(fd)
