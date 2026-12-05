"""Create an empty website text file without overwriting existing files."""

import os

from site_edit import editable_name, open_directory


def create_file(root, directory, name):
    editable_name(name)

    dfd = open_directory(root, directory)

    try:
        fd = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o640,
            dir_fd=dfd,
        )

        try:
            os.fsync(fd)
        finally:
            os.close(fd)

        os.fsync(dfd)

        return {
            "ok": True,
            "name": name,
            "directory": directory,
        }

    except FileExistsError:
        return {
            "ok": False,
            "error": "A file or folder with this name already exists.",
        }

    finally:
        os.close(dfd)
