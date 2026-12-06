import os
import re
import stat

from site_rename import site_home_traversable

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def check_component(name):
    if (
        not isinstance(name, str)
        or name in ("", ".", "..")
        or len(name.encode("utf-8")) > 255
        or "/" in name
        or "\\" in name
        or "\x00" in name
        or any(ord(c) < 32 or ord(c) == 127 for c in name)
    ):
        raise ValueError("Invalid folder name")
    return name


def create_folder(root, directory, name):
    check_component(name)

    if not isinstance(directory, str) or len(directory) > 2048:
        raise ValueError("Invalid directory")

    parts = [] if directory == "" else directory.split("/")
    for part in parts:
        check_component(part)

    fd = os.open(root, DIR_FLAGS)

    try:
        root_stat = os.fstat(fd)
        info = root_stat
        uid = os.geteuid()
        device = root_stat.st_dev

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

        root_device = root_stat.st_dev

        # A root-owned site root (see the anchor check above) has a
        # root-owned home/ directory; see site_home_traversable.
        root_is_root_owned = root_stat.st_uid == 0

        for index, part in enumerate(parts):
            next_fd = os.open(part, DIR_FLAGS, dir_fd=fd)
            info = os.fstat(next_fd)

            if (
                (info.st_uid != os.geteuid() or info.st_dev != root_device)
                and not site_home_traversable(
                    part, index, root_is_root_owned, info, root_device
                )
            ):
                os.close(next_fd)
                raise ValueError("Directory ownership or filesystem mismatch")

            os.close(fd)
            fd = next_fd

        try:
            os.mkdir(name, mode=0o755, dir_fd=fd)
        except FileExistsError:
            return {
                "ok": False,
                "error": "A file or folder with this name already exists."
            }

        info = os.stat(name, dir_fd=fd, follow_symlinks=False)

        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise OSError("Created folder verification failed")

        return {
            "ok": True,
            "name": name,
            "directory": directory
        }

    finally:
        os.close(fd)
