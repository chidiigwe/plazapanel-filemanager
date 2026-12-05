#!/usr/bin/env python3
"""PlazaPanel: bounded ZIP creation for selected files and folders.

Development pilot. Execute only as the website's Linux user.
"""

import os
import secrets
import stat
import zipfile

from safe_mutations import (
    FileError, open_root, parent_fd, parts,
    validate_directory, rename_entry
)

MAX_ITEMS = 50
MAX_FILES = 500
MAX_TOTAL = 100 * 1024 * 1024
MAX_SINGLE = 50 * 1024 * 1024
MAX_DEPTH = 16


def create_selection_zip(root, directory, names, destination):
    if not isinstance(names, list) or not 1 <= len(names) <= MAX_ITEMS:
        raise FileError("Invalid selection")

    if not isinstance(destination, str):
        raise FileError("Invalid archive name")

    if parts(destination) != [destination] or not destination.endswith(".zip"):
        raise FileError("Invalid archive name")

    if any(not isinstance(n, str) or parts(n) != [n] for n in names):
        raise FileError("Invalid selected name")

    if len(set(names)) != len(names) or destination in names:
        raise FileError("Conflicting selection")

    directory_parts = [] if directory == "" else parts(directory)
    root_fd = open_root(root)

    try:
        folder = os.dup(root_fd)
        try:
            for component in directory_parts:
                following = os.open(
                    component,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=folder
                )
                os.close(folder)
                folder = following

            # The site root itself is ISPConfig-owned (root);
            # validate_directory accepts it only when the
            # root fd is passed, as create_folder does.
            validate_directory(folder, root_fd)

            temporary = ".plazapanel-zip-" + secrets.token_hex(16)
            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=folder
            )

            published = False

            try:
                count = 0
                total = 0

                with os.fdopen(fd, "wb") as output:
                    with zipfile.ZipFile(
                        output, "w", compression=zipfile.ZIP_DEFLATED
                    ) as archive:

                        def walk(parent, name, archive_name, depth):
                            nonlocal count, total

                            if depth > MAX_DEPTH:
                                raise FileError("Folder too deep")

                            child = os.open(
                                name,
                                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                dir_fd=parent
                            )

                            try:
                                info = os.fstat(child)

                                if info.st_uid != os.geteuid():
                                    raise FileError("Ownership mismatch")

                                if stat.S_ISDIR(info.st_mode):
                                    archive.writestr(archive_name + "/", b"")

                                    with os.scandir(child) as iterator:
                                        children = sorted(x.name for x in iterator)

                                    for entry in children:
                                        if parts(entry) != [entry]:
                                            raise FileError("Invalid folder entry")

                                        walk(
                                            child, entry,
                                            archive_name + "/" + entry,
                                            depth + 1
                                        )

                                elif stat.S_ISREG(info.st_mode):
                                    if info.st_nlink != 1:
                                        raise FileError("Hardlink denied")

                                    if info.st_size > MAX_SINGLE:
                                        raise FileError("File too large")

                                    count += 1
                                    if count > MAX_FILES:
                                        raise FileError("Too many files")

                                    with archive.open(archive_name, "w") as target:
                                        size = 0

                                        while True:
                                            chunk = os.read(child, 65536)
                                            if not chunk:
                                                break

                                            size += len(chunk)
                                            total += len(chunk)

                                            if (
                                                size > MAX_SINGLE or
                                                total > MAX_TOTAL
                                            ):
                                                raise FileError("Archive size limit")

                                            target.write(chunk)
                                else:
                                    raise FileError("Unsupported file type")
                            finally:
                                os.close(child)

                        for name in names:
                            walk(folder, name, name, 0)

                    output.flush()
                    os.fsync(output.fileno())

                temporary_relative = "/".join(
                    directory_parts + [temporary]
                )
                destination_relative = "/".join(
                    directory_parts + [destination]
                )

                rename_entry(root, temporary_relative, destination_relative)
                published = True

            finally:
                if not published:
                    try:
                        os.unlink(temporary, dir_fd=folder)
                    except FileNotFoundError:
                        pass
        finally:
            os.close(folder)
    finally:
        os.close(root_fd)

    return destination
