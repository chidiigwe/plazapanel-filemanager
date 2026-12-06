#!/usr/bin/env python3
"""Single-request, socket-activated PlazaPanel upload worker."""

import hashlib
import json
import os
import socket
import stat
import sys
import uuid

from plazapanel_ipc_auth import reject, verify_peer
from site_rename import site_home_traversable
from upload_policy import (
    BlockedExecutableError,
    check_filename,
    is_public_web_root,
    is_web_directory,
)

MAX_FILE = 500 * 1024 * 1024
MAX_HEADER = 4096
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def component(name):
    if (
        not isinstance(name, str)
        or name in ("", ".", "..")
        or len(name.encode("utf-8")) > 255
        or "/" in name
        or "\\" in name
        or "\x00" in name
        or any(ord(c) < 32 or ord(c) == 127 for c in name)
    ):
        raise ValueError("Invalid filename or directory")
    return name


def target_directory(root, directory):
    if not isinstance(directory, str) or len(directory) > 2048:
        raise ValueError("Invalid directory")

    fd = os.open(root, DIR_FLAGS)
    try:
        st = os.fstat(fd)
        info = st
        uid = os.geteuid()
        device = st.st_dev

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

        device = st.st_dev

        # A root-owned site root (see the anchor check above) has a
        # root-owned home/ directory; see site_home_traversable.
        root_is_root_owned = st.st_uid == 0

        for index, part in enumerate(
            [] if directory == "" else directory.split("/")
        ):
            component(part)

            child = os.open(part, DIR_FLAGS, dir_fd=fd)
            info = os.fstat(child)

            if (
                (info.st_uid != os.geteuid() or info.st_dev != device)
                and not site_home_traversable(
                    part, index, root_is_root_owned, info, device
                )
            ):
                os.close(child)
                raise ValueError("Directory ownership mismatch")

            os.close(fd)
            fd = child

        return fd

    except BaseException:
        os.close(fd)
        raise


def receive_header(sock):
    header = bytearray()

    while len(header) <= MAX_HEADER:
        ch = sock.recv(1)

        if not ch:
            raise ValueError("Missing upload header")

        if ch == b"\n":
            break

        header.extend(ch)
    else:
        raise ValueError("Upload header too large")

    if len(header) > MAX_HEADER:
        raise ValueError("Upload header too large")

    data = json.loads(header.decode("utf-8"))

    if not isinstance(data, dict) or set(data) != {
        "directory", "filename", "size", "sha256"
    }:
        raise ValueError("Invalid upload request")

    return data


def upload(sock, root):
    header = receive_header(sock)

    name = component(header["filename"])

    # Path-aware executable policy: a worker rooted at web/ treats
    # every target as public web; a worker rooted at the site root
    # treats only targets inside web/ as public web, so script
    # files (.sh/.cgi/.pl) may land at the root or in django/
    # -- where the web server cannot execute them -- but never
    # inside web/. .py is no longer blocked anywhere (Dec 6, 2026
    # decision: Python files may go anywhere, including web/,
    # where Django projects are sometimes deployed). PHP-family
    # extensions stay refused everywhere.
    directory = header["directory"]
    public_web = is_public_web_root(root) or (
        isinstance(directory, str) and is_web_directory(directory)
    )
    check_filename(name, public_web)

    size = header["size"]
    digest = header["sha256"]

    if (
        isinstance(size, bool)
        or not isinstance(size, int)
        or size < 0
        or size > MAX_FILE
        or not isinstance(digest, str)
        or len(digest) != 64
        or any(c not in "0123456789abcdef" for c in digest)
    ):
        raise ValueError("Invalid upload size or checksum")

    fd = target_directory(root, header["directory"])
    temporary = ".plazapanel-upload-" + uuid.uuid4().hex
    created = False

    try:
        # Refuse an existing destination, including a symbolic link.
        try:
            os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError("A file with this name already exists")

        output_fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=fd
        )
        created = True

        hasher = hashlib.sha256()
        remaining = size

        try:
            while remaining:
                chunk = sock.recv(min(65536, remaining))

                if not chunk:
                    raise ValueError("Incomplete upload")

                hasher.update(chunk)

                view = memoryview(chunk)
                while view:
                    written = os.write(output_fd, view)
                    if written <= 0:
                        raise OSError("Upload write failed")
                    view = view[written:]

                remaining -= len(chunk)

            if hasher.hexdigest() != digest:
                raise ValueError("Upload checksum mismatch")

            os.fsync(output_fd)

        finally:
            os.close(output_fd)

        # Hard-link installation fails when the name already exists.
        # The temporary name is then removed.
        os.link(
            temporary,
            name,
            src_dir_fd=fd,
            dst_dir_fd=fd,
            follow_symlinks=False
        )

        os.unlink(temporary, dir_fd=fd)
        created = False

        return {"ok": True, "filename": name, "size": size}

    finally:
        if created:
            try:
                os.unlink(temporary, dir_fd=fd)
            except FileNotFoundError:
                pass

        os.close(fd)


def main():
    root = sys.argv[1]

    # systemd StandardInput=socket supplies the accepted connection.
    sock = socket.socket(fileno=os.dup(0))
    sock.settimeout(900)

    if not verify_peer(sock):
        reject(sock)
        return

    try:
        try:
            response = upload(sock, root)
        except BlockedExecutableError as exc:
            response = {
                "ok": False,
                "error": str(exc),
            }
        except FileExistsError:
            response = {
                "ok": False,
                "error": "A file with this name already exists."
            }
        except (ValueError, OSError, UnicodeError) as exc:
            print(
                "PlazaPanel upload rejected: "
                + type(exc).__name__,
                file=sys.stderr,
                flush=True
            )
            response = {
                "ok": False,
                "error": "Upload rejected or incomplete."
            }

        sock.sendall(
            (json.dumps(response) + "\n").encode("utf-8")
        )

    finally:
        sock.close()


if __name__ == "__main__":
    main()
