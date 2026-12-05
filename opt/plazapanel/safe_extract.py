#!/usr/bin/env python3
"""PlazaPanel 0.9.35.3: experimental bounded ZIP extraction.

Offline module. Extracts into a new directory only.
Not yet exposed through HTTP or the site socket.
"""

import os
import secrets
import shutil
import stat
import zipfile

from safe_mutations import (
    FileError, open_root, parent_fd, parts, rename_entry,
    validate_directory,
)

MAX_ARCHIVE = 60 * 1024 * 1024
MAX_ENTRIES = 1000
MAX_FILE = 50 * 1024 * 1024
MAX_TOTAL = 100 * 1024 * 1024


def validate_archive(archive):
    infos = archive.infolist()

    if not 1 <= len(infos) <= MAX_ENTRIES:
        raise FileError("Invalid ZIP entry count")

    seen = set()
    total = 0

    for info in infos:
        raw = info.filename
        name = raw.rstrip("/") if info.is_dir() else raw

        components = parts(name)
        canonical = "/".join(components)

        if canonical in seen:
            raise FileError("Duplicate ZIP entry")

        seen.add(canonical)

        mode = info.external_attr >> 16
        kind = stat.S_IFMT(mode)

        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise FileError("Unsupported ZIP entry type")

        if info.flag_bits & 1:
            raise FileError("Encrypted ZIP entry denied")

        if info.file_size > MAX_FILE:
            raise FileError("ZIP member too large")

        total += info.file_size

        if total > MAX_TOTAL:
            raise FileError("ZIP expansion limit exceeded")

    for info in infos:
        if info.is_dir():
            continue

        name = info.filename
        segments = name.split("/")

        for index in range(1, len(segments)):
            if "/".join(segments[:index]) in seen:
                # Existing parent must be an actual directory.
                parent = archive.getinfo(
                    "/".join(segments[:index]) + "/"
                ) if "/".join(segments[:index]) + "/" in archive.namelist() else None

                if parent is None or not parent.is_dir():
                    raise FileError("ZIP parent conflicts with file")

    return infos


def _extract_zip_into_new_directory(root, source, destination):
    """Extract a ZIP into a new, initially empty directory."""

    parts(source)
    parts(destination)

    root_fd = open_root(root)

    try:
        source_parent, source_name = parent_fd(root_fd, source)

        try:
            validate_directory(source_parent)

            source_fd = os.open(
                source_name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=source_parent,
            )

            try:
                info = os.fstat(source_fd)

                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_nlink != 1
                    or info.st_size > MAX_ARCHIVE
                ):
                    raise FileError("Unsafe ZIP source")

                with os.fdopen(os.dup(source_fd), "rb") as stream:
                    with zipfile.ZipFile(stream) as archive:
                        infos = validate_archive(archive)

                        destination_parent, destination_name = (
                            parent_fd(root_fd, destination)
                        )

                        try:
                            validate_directory(destination_parent)

                            os.mkdir(
                                destination_name, 0o700,
                                dir_fd=destination_parent
                            )

                            directory_fd = os.open(
                                destination_name,
                                os.O_RDONLY | os.O_DIRECTORY |
                                os.O_NOFOLLOW,
                                dir_fd=destination_parent
                            )

                            try:
                                total_written = 0

                                for member in infos:
                                    components = parts(
                                        member.filename.rstrip("/")
                                    )

                                    current = os.dup(directory_fd)

                                    try:
                                        parents = (
                                            components if member.is_dir()
                                            else components[:-1]
                                        )

                                        for component in parents:
                                            try:
                                                os.mkdir(
                                                    component, 0o750,
                                                    dir_fd=current
                                                )
                                            except FileExistsError:
                                                pass

                                            following = os.open(
                                                component,
                                                os.O_RDONLY |
                                                os.O_DIRECTORY |
                                                os.O_NOFOLLOW,
                                                dir_fd=current
                                            )
                                            validate_directory(following)
                                            os.close(current)
                                            current = following

                                        if member.is_dir():
                                            continue

                                        file_fd = os.open(
                                            components[-1],
                                            os.O_WRONLY |
                                            os.O_CREAT |
                                            os.O_EXCL |
                                            os.O_NOFOLLOW,
                                            0o640,
                                            dir_fd=current
                                        )

                                        with os.fdopen(file_fd, "wb") as output:
                                            with archive.open(member) as incoming:
                                                written = 0

                                                while True:
                                                    chunk = incoming.read(65536)
                                                    if not chunk:
                                                        break

                                                    written += len(chunk)
                                                    total_written += len(chunk)

                                                    if (
                                                        written > MAX_FILE
                                                        or total_written > MAX_TOTAL
                                                    ):
                                                        raise FileError(
                                                            "ZIP extraction limit exceeded"
                                                        )

                                                    output.write(chunk)
                                    finally:
                                        os.close(current)
                            finally:
                                os.close(directory_fd)
                        finally:
                            os.close(destination_parent)
            finally:
                os.close(source_fd)
        finally:
            os.close(source_parent)
    finally:
        os.close(root_fd)



def extract_zip(root, source, destination):
    """Extract privately, then publish without overwriting."""

    components = parts(destination)
    parent_components = components[:-1]

    temporary_name = (
        ".plazapanel-extract-" + secrets.token_hex(16)
    )

    temporary = "/".join(
        parent_components + [temporary_name]
    )

    published = False

    try:
        _extract_zip_into_new_directory(
            root, source, temporary
        )

        rename_entry(root, temporary, destination)
        published = True

    finally:
        if not published:
            # Experimental cleanup: this private staging directory is
            # created by the website user. Further race hardening is
            # required before exposing extraction to HTTP.
            temporary_path = os.path.join(root, *parts(temporary))

            if os.path.isdir(temporary_path):
                shutil.rmtree(temporary_path)
