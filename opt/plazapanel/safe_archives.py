#!/usr/bin/env python3
"""PlazaPanel 0.9.35.2: experimental ZIP creation.

Offline module only. Not connected to the web interface.
"""

import os
import secrets
import stat
import zipfile

from safe_mutations import (
    FileError,
    open_root,
    parent_fd,
    parts,
    validate_directory,
    rename_entry,
)

MAX_FILES = 100
MAX_TOTAL = 50 * 1024 * 1024
MAX_FILE = 20 * 1024 * 1024


def read_binary(root_fd, path):
    parent, name = parent_fd(root_fd, path)

    try:
        validate_directory(parent)

        fd = os.open(
            name,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=parent
        )

        try:
            info = os.fstat(fd)

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_nlink != 1
                or info.st_size > MAX_FILE
            ):
                raise FileError("Unsafe archive source")

            data = bytearray()

            while len(data) <= MAX_FILE:
                chunk = os.read(fd, 65536)

                if not chunk:
                    break

                data.extend(chunk)

            if len(data) > MAX_FILE:
                raise FileError("Archive source too large")

            return bytes(data)

        finally:
            os.close(fd)

    finally:
        os.close(parent)


def create_zip(root, sources, destination):
    if not isinstance(sources, list):
        raise FileError("Invalid archive selection")

    if not 1 <= len(sources) <= MAX_FILES:
        raise FileError("Invalid file count")

    if len(sources) != len(set(sources)):
        raise FileError("Duplicate archive entry")

    if not isinstance(destination, str):
        raise FileError("Invalid destination")

    parts(destination)

    if not destination.lower().endswith(".zip"):
        raise FileError("Destination must end in .zip")

    if destination in sources:
        raise FileError("Cannot archive destination into itself")

    root_fd = open_root(root)

    try:
        parent, name = parent_fd(root_fd, destination)

        try:
            validate_directory(parent)

            temporary = ".plazapanel-" + secrets.token_hex(16)

            fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT |
                os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=parent
            )

            committed = False

            try:
                total = 0

                with os.fdopen(fd, "wb") as output:
                    with zipfile.ZipFile(
                        output,
                        "w",
                        compression=zipfile.ZIP_DEFLATED
                    ) as archive:

                        for source in sources:
                            components = parts(source)
                            data = read_binary(root_fd, source)

                            total += len(data)

                            if total > MAX_TOTAL:
                                raise FileError(
                                    "Archive input limit exceeded"
                                )

                            archive.writestr(
                                "/".join(components),
                                data
                            )

                    output.flush()
                    os.fsync(output.fileno())

                temporary_path = (
                    "/".join(parts(destination)[:-1] + [temporary])
                )

                rename_entry(
                    root,
                    temporary_path,
                    destination
                )

                committed = True

            finally:
                if not committed:
                    try:
                        os.unlink(temporary, dir_fd=parent)
                    except FileNotFoundError:
                        pass

        finally:
            os.close(parent)

    finally:
        os.close(root_fd)


def create_folder_zip(root, source, destination):
    """Experimental bounded recursive ZIP of one website folder.

    Never follows symlinks. Output must be outside the source tree.
    Not exposed to HTTP or IPC.
    """
    source_parts = parts(source)
    destination_parts = parts(destination)

    if not destination.endswith(".zip"):
        raise FileError("Destination must be a ZIP file")

    # Prevent putting the ZIP inside the folder being archived.
    if destination_parts[:len(source_parts)] == source_parts:
        raise FileError("Archive cannot be inside its source folder")

    root_fd = open_root(root)

    try:
        src_parent, src_name = parent_fd(root_fd, source)
        try:
            validate_directory(src_parent)

            src_fd = os.open(
                src_name,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=src_parent,
            )
        finally:
            os.close(src_parent)

        try:
            validate_directory(src_fd)

            dst_parent, dst_name = parent_fd(root_fd, destination)

            try:
                validate_directory(dst_parent)

                temporary = ".plazapanel-" + secrets.token_hex(16)
                output_fd = os.open(
                    temporary,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=dst_parent,
                )

                published = False

                try:
                    count = 0
                    total = 0

                    with os.fdopen(output_fd, "wb") as output:
                        with zipfile.ZipFile(
                            output, "w",
                            compression=zipfile.ZIP_DEFLATED
                        ) as archive:

                            def walk(directory_fd, prefix, depth):
                                nonlocal count, total

                                if depth > 16:
                                    raise FileError("Folder nesting too deep")

                                validate_directory(directory_fd)

                                with os.scandir(directory_fd) as entries:
                                    names = sorted(entry.name for entry in entries)

                                for name in names:
                                    if name in (".", ".."):
                                        raise FileError("Unsafe folder entry")

                                    parts(name)

                                    fd = os.open(
                                        name,
                                        os.O_RDONLY | os.O_NOFOLLOW |
                                        os.O_NONBLOCK,
                                        dir_fd=directory_fd,
                                    )

                                    try:
                                        info = os.fstat(fd)

                                        if info.st_uid != os.geteuid():
                                            raise FileError("Ownership mismatch")

                                        member = prefix + name

                                        if stat.S_ISDIR(info.st_mode):
                                            walk(fd, member + "/", depth + 1)

                                        elif stat.S_ISREG(info.st_mode):
                                            if info.st_nlink != 1:
                                                raise FileError("Hardlink denied")

                                            if info.st_size > MAX_FILE:
                                                raise FileError("File too large")

                                            count += 1

                                            if count > MAX_FILES:
                                                raise FileError("Too many files")

                                            chunks = []
                                            size = 0

                                            while True:
                                                chunk = os.read(fd, 65536)
                                                if not chunk:
                                                    break

                                                size += len(chunk)

                                                if size > MAX_FILE:
                                                    raise FileError("File too large")

                                                chunks.append(chunk)

                                            total += size

                                            if total > MAX_TOTAL:
                                                raise FileError("Folder exceeds ZIP limit")

                                            archive.writestr(
                                                member, b"".join(chunks)
                                            )

                                        else:
                                            raise FileError(
                                                "Unsupported filesystem entry"
                                            )
                                    finally:
                                        os.close(fd)

                            walk(src_fd, src_name + "/", 0)

                        output.flush()
                        os.fsync(output.fileno())

                    temporary_path = "/".join(
                        destination_parts[:-1] + [temporary]
                    )

                    rename_entry(root, temporary_path, destination)
                    published = True

                finally:
                    if not published:
                        try:
                            os.unlink(temporary, dir_fd=dst_parent)
                        except FileNotFoundError:
                            pass

            finally:
                os.close(dst_parent)

        finally:
            os.close(src_fd)

    finally:
        os.close(root_fd)
