"""Copy or move website-owned files and directories.

Operations stay within one configured File Manager root.
No overwriting, symlink traversal, or cross-device transfers.
"""

import errno
import os
import shutil
import stat
import uuid

from site_rename import (
    valid_name,
    open_target_directory,
    libc,
    RENAME_NOREPLACE,
)

from upload_policy import blocked_extension, is_web_directory

DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
MAX_ITEMS = 50
MAX_ENTRIES = 10000
MAX_COPY_BYTES = 1024 * 1024 * 1024


def rename_noreplace(src_fd, name, dst_fd, destination):
    import ctypes

    result = libc.renameat2(
        src_fd, os.fsencode(name),
        dst_fd, os.fsencode(destination),
        RENAME_NOREPLACE,
    )
    if result:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))


def checked(fd, name, device):
    info = os.stat(name, dir_fd=fd, follow_symlinks=False)

    if info.st_uid != os.geteuid() or info.st_dev != device:
        raise ValueError("Item ownership or filesystem mismatch")

    if stat.S_ISREG(info.st_mode):
        if info.st_nlink != 1:
            raise ValueError("Hard-linked files are unsupported")
    elif not stat.S_ISDIR(info.st_mode):
        raise ValueError("Only regular files and folders are supported")

    return info


def copy_tree(src_fd, name, dst_fd, new_name, state, device):
    info = checked(src_fd, name, device)
    state["entries"] += 1

    if state["entries"] > MAX_ENTRIES:
        raise ValueError("Copy contains too many entries")

    if stat.S_ISDIR(info.st_mode):
        os.mkdir(new_name, 0o700, dir_fd=dst_fd)

        input_dir = os.open(name, DIR, dir_fd=src_fd)
        output_dir = os.open(new_name, DIR, dir_fd=dst_fd)

        try:
            if os.fstat(input_dir).st_ino != info.st_ino:
                raise ValueError("Source directory changed")

            for entry in os.scandir(input_dir):
                valid_name(entry.name)
                copy_tree(
                    input_dir, entry.name,
                    output_dir, entry.name,
                    state, device,
                )
        finally:
            os.close(output_dir)
            os.close(input_dir)

    else:
        state["bytes"] += info.st_size
        if state["bytes"] > MAX_COPY_BYTES:
            raise ValueError("Copy exceeds the 1 GiB limit")

        input_fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=src_fd
        )

        try:
            current = os.fstat(input_fd)

            if (
                not stat.S_ISREG(current.st_mode)
                or current.st_ino != info.st_ino
                or current.st_dev != device
                or current.st_nlink != 1
            ):
                raise ValueError("Source file changed")

            output_fd = os.open(
                new_name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=dst_fd,
            )

            try:
                copied = 0

                while True:
                    chunk = os.read(input_fd, 65536)
                    if not chunk:
                        break

                    copied += len(chunk)

                    if copied > info.st_size:
                        raise ValueError("Source grew during copying")

                    view = memoryview(chunk)
                    while view:
                        written = os.write(output_fd, view)
                        if written <= 0:
                            raise OSError("Copy write failed")
                        view = view[written:]

                if copied != info.st_size:
                    raise ValueError("Source changed during copying")

                os.fsync(output_fd)
            finally:
                os.close(output_fd)
        finally:
            os.close(input_fd)


def transfer(root, directory, destination, names, operation):
    if operation not in ("copy_selected", "move_selected"):
        raise ValueError("Unsupported transfer")

    if (
        not isinstance(names, list)
        or not 1 <= len(names) <= MAX_ITEMS
        or any(not isinstance(n, str) for n in names)
    ):
        raise ValueError("Invalid selection")

    for name in names:
        valid_name(name)

    if len(set(names)) != len(names):
        raise ValueError("Duplicate filenames")

    if not isinstance(destination, str) or len(destination) > 2048:
        raise ValueError("Invalid destination")

    if not isinstance(directory, str) or len(directory) > 2048:
        raise ValueError("Invalid source directory")

    source_parts = [] if directory == "" else directory.split("/")
    target_parts = [] if destination == "" else destination.split("/")

    for part in source_parts + target_parts:
        valid_name(part)

    if source_parts == target_parts:
        raise ValueError("Choose a different destination folder")

    # Moving must not carry a PHP-family executable into the public
    # web docroot from elsewhere: create/edit already forbid .php,
    # and a move would otherwise bypass that. Other script
    # extensions stay allowed: .py files already live under web/.
    if is_web_directory(destination):
        for name in names:
            if blocked_extension(name, public_web=False) is not None:
                raise ValueError("Executable file type is not allowed.")

    source_fd = open_target_directory(root, directory)
    target_fd = None

    try:
        target_fd = open_target_directory(root, destination)
        device = os.fstat(source_fd).st_dev

        if os.fstat(target_fd).st_dev != device:
            raise ValueError("Cross-device transfer is unsupported")

        # Preflight the complete selection before changing anything.
        for name in names:
            info = checked(source_fd, name, device)

            if (
                stat.S_ISDIR(info.st_mode)
                and target_parts[:len(source_parts) + 1]
                    == source_parts + [name]
            ):
                raise ValueError(
                    "Cannot transfer a folder into itself"
                )

            try:
                os.stat(
                    name, dir_fd=target_fd,
                    follow_symlinks=False,
                )
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError(
                    f"Destination already contains: {name}"
                )

        completed = []
        state = {"entries": 0, "bytes": 0}

        for name in names:
            if operation == "move_selected":
                rename_noreplace(
                    source_fd, name, target_fd, name
                )
            else:
                temporary = (
                    ".plazapanel-copy-" + uuid.uuid4().hex
                )

                try:
                    copy_tree(
                        source_fd, name,
                        target_fd, temporary,
                        state, device,
                    )
                    rename_noreplace(
                        target_fd, temporary, target_fd, name
                    )
                finally:
                    try:
                        info = os.stat(
                            temporary,
                            dir_fd=target_fd,
                            follow_symlinks=False,
                        )
                    except FileNotFoundError:
                        pass
                    else:
                        if stat.S_ISDIR(info.st_mode):
                            shutil.rmtree(
                                temporary, dir_fd=target_fd
                            )
                        else:
                            os.unlink(
                                temporary, dir_fd=target_fd
                            )

            completed.append(name)

        return {
            "ok": True,
            "operation": operation,
            "completed": completed,
            "destination": destination,
        }

    finally:
        if target_fd is not None:
            os.close(target_fd)
        os.close(source_fd)
