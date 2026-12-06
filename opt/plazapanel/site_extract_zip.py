#!/usr/bin/env python3
"""Safely extract a ZIP into a NEW Django application directory.

Runs as the website's Unix user, never root.
Preview by default; --apply performs extraction.
Linux renameat2 ensures installation cannot overwrite a destination.
"""

import argparse
import ctypes
import os
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path

from upload_policy import (
    blocked_extension,
    is_public_web_root,
    is_web_directory,
)

MAX_ZIP = 500 * 1024 * 1024
MAX_TOTAL = 2 * 1024 * 1024 * 1024
MAX_FILES = 20000
MAX_DEPTH = 32
MAX_RATIO = 250
RENAME_NOREPLACE = 1

NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")


def check_root(path):
    if not path.is_absolute():
        raise ValueError("Workspace must be absolute")

    info = path.lstat()

    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("Invalid workspace")

    if info.st_uid != os.geteuid():
        # ISPConfig site roots are root-owned; anchor identity on
        # the web/ docroot, owned by this worker's user -- the same
        # anchor open_target_directory uses below. The site root
        # carries a POSIX ACL whose mask sets group-write mode bits,
        # so raw mode bits cannot judge it; the anchor, the
        # root-owned group, and the ban on other-write bound it
        # instead. The group-writable branch below is skipped for
        # a root-owned site root.
        if info.st_uid != 0 or info.st_gid != 0:
            raise ValueError("Workspace ownership mismatch")

        if info.st_mode & 0o002:
            raise ValueError("Unsafe workspace permissions")

        web_path = path / "web"
        web_info = web_path.lstat()

        if (
            not stat.S_ISDIR(web_info.st_mode)
            or web_info.st_uid != os.geteuid()
            or web_info.st_dev != info.st_dev
            or web_path.resolve(strict=True) != web_path
        ):
            raise ValueError("Workspace ownership mismatch")

    elif info.st_mode & 0o022:
        # ISPConfig public web directories may use mode 0770.
        # Never allow other-writable directories.
        if info.st_mode & 0o002:
            raise ValueError("Unsafe workspace permissions")

        import grp
        import pwd

        website_dir = path.parent
        client_dir = website_dir.parent

        valid_public_root = (
            path.name == "web"
            and re.fullmatch(r"web[1-9][0-9]*", website_dir.name)
            and re.fullmatch(r"client[1-9][0-9]*", client_dir.name)
            and client_dir.parent == Path("/var/www/clients")
            and pwd.getpwuid(os.geteuid()).pw_name == website_dir.name
            and grp.getgrgid(info.st_gid).gr_name == client_dir.name
            and info.st_gid == os.getegid()
            and stat.S_IMODE(info.st_mode) == 0o770
        )

        if not valid_public_root:
            raise ValueError("Unsafe workspace permissions")

    if path.resolve(strict=True) != path:
        raise ValueError("Workspace is redirected")


def component(value):
    if (
        not isinstance(value, str)
        or value in ("", ".", "..")
        or "/" in value
        or "\\" in value
        or "\x00" in value
        or len(value.encode("utf-8")) > 255
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise ValueError("Invalid archive path component")


def inspect_zip(z, public_web=False):
    entries = z.infolist()
    if not entries or len(entries) > MAX_FILES:
        raise ValueError("Invalid archive entry count")

    total = 0
    files = set()
    dirs = set()
    checked = []

    for item in entries:
        name = item.filename

        if (
            not name
            or name.startswith("/")
            or "\\" in name
            or "\x00" in name
            or len(name.encode("utf-8")) > 2048
        ):
            raise ValueError("Unsafe archive path")

        is_dir = item.is_dir()
        parts = name.rstrip("/").split("/")

        if len(parts) > MAX_DEPTH:
            raise ValueError("Archive nesting limit exceeded")

        for part in parts:
            component(part)

        relative = "/".join(parts)

        mode = (item.external_attr >> 16) & 0xFFFF
        kind = stat.S_IFMT(mode)

        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ValueError("Archive contains special files")

        if kind == stat.S_IFDIR and not is_dir:
            raise ValueError("Directory type mismatch")

        if kind == stat.S_IFREG and is_dir:
            raise ValueError("File type mismatch")

        if item.flag_bits & 0x1:
            raise ValueError("Encrypted archives are unsupported")

        if item.file_size < 0 or item.compress_size < 0:
            raise ValueError("Invalid archive sizes")

        total += item.file_size

        if total > MAX_TOTAL:
            raise ValueError("Uncompressed size exceeds 2 GiB")

        if (
            item.file_size > 0
            and item.file_size >
            MAX_RATIO * max(1, item.compress_size)
        ):
            raise ValueError("Compression ratio exceeds safe limit")

        parents = [
            "/".join(parts[:i])
            for i in range(1, len(parts))
        ]

        dirs.update(parents)

        if is_dir:
            dirs.add(relative)
        else:
            ext = blocked_extension(parts[-1], public_web)
            if ext is not None:
                raise ValueError(
                    "Executable file type is not allowed in this "
                    f"archive: {parts[-1]}"
                )
            if relative in files:
                raise ValueError("Duplicate archive filename")
            files.add(relative)

        checked.append((item, parts, is_dir))

    if files & dirs:
        raise ValueError("File/directory path collision")

    return checked, total



def set_public_permissions(stage, public_web):
    """Prepare newly extracted public website files for Apache.

    Never modify existing website files or Django workspace files.
    Applies whenever the extraction target is the public web
    docroot, whether the worker itself is rooted at web/ or at
    the site root with a target directory inside web/.
    """
    if not public_web:
        return

    owner = os.geteuid()
    device = stage.lstat().st_dev

    for current, directories, files in os.walk(
        stage, topdown=True, followlinks=False
    ):
        for name in directories + files:
            item = Path(current) / name
            info = item.lstat()

            if info.st_uid != owner or info.st_dev != device:
                raise ValueError("Unsafe extracted ownership")

            if stat.S_ISLNK(info.st_mode):
                raise ValueError("Extracted symbolic links are forbidden")

            if stat.S_ISDIR(info.st_mode):
                os.chmod(item, 0o755, follow_symlinks=False)
            elif stat.S_ISREG(info.st_mode):
                if info.st_nlink != 1:
                    raise ValueError("Hard-linked extracted file")
                os.chmod(item, 0o644, follow_symlinks=False)
            else:
                raise ValueError("Unsupported extracted file type")

    os.chmod(stage, 0o755, follow_symlinks=False)


def install_no_replace(root_fd, source, target):
    libc = ctypes.CDLL(None, use_errno=True)

    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise RuntimeError("renameat2 is unavailable")

    renameat2.argtypes = [
        ctypes.c_int, ctypes.c_char_p,
        ctypes.c_int, ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int

    result = renameat2(
        root_fd, os.fsencode(source),
        root_fd, os.fsencode(target),
        RENAME_NOREPLACE,
    )

    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--directory", default="")
    parser.add_argument("--archive", required=True)
    parser.add_argument("--destination", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    if os.geteuid() == 0:
        parser.error("Extraction must not run as root")

    root = Path(args.root)
    check_root(root)

    if not NAME_RE.fullmatch(args.archive):
        parser.error("Invalid archive filename")

    if not args.archive.lower().endswith(".zip"):
        parser.error("Only ZIP archives are supported")

    if not NAME_RE.fullmatch(args.destination):
        parser.error("Invalid destination name")

    if args.destination.startswith("."):
        parser.error("Hidden destinations are unsupported")

    from site_rename import open_target_directory

    root_fd = open_target_directory(str(root), args.directory)
    # Keep the directory descriptor open for the entire operation.
    # /proc/self/fd refers to that validated directory.
    target_root = Path(f"/proc/self/fd/{root_fd}")
    stage = None

    try:
        try:
            os.stat(
                args.destination,
                dir_fd=root_fd,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(
                "Destination already exists; extraction refused"
            )

        archive_fd = os.open(
            args.archive,
            os.O_RDONLY | os.O_NOFOLLOW,
            dir_fd=root_fd,
        )

        with os.fdopen(archive_fd, "rb") as archive_file:
            info = os.fstat(archive_file.fileno())

            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_size > MAX_ZIP
            ):
                raise ValueError("Invalid archive ownership or size")

            with zipfile.ZipFile(archive_file) as z:
                # Path-aware executable policy, as in
                # site_upload.py: the target is public web when
                # the worker is rooted at web/ or the target
                # directory is inside web/. A .sh inside an
                # archive extracted at the site root is allowed;
                # the same archive extracted into web/ is refused.
                # .py is allowed everywhere (Dec 6, 2026).
                public_web = is_public_web_root(root) or (
                    is_web_directory(args.directory)
                )
                checked, total = inspect_zip(
                    z, public_web=public_web
                )

                print("Archive:", args.archive)
                print("Destination:", args.destination)
                print("Entries:", len(checked))
                print("Uncompressed bytes:", total)

                if not args.apply:
                    print("VALIDATION PASSED: no files extracted")
                    return

                disk = os.statvfs(root)
                available = disk.f_bavail * disk.f_frsize

                if total + 100 * 1024 * 1024 > available:
                    raise ValueError("Insufficient free storage")

                stage = Path(tempfile.mkdtemp(
                    prefix=".plazapanel-extract-",
                    dir=target_root,
                ))

                extracted = 0

                for item, parts, is_dir in checked:
                    target = stage.joinpath(*parts)

                    if is_dir:
                        target.mkdir(
                            mode=0o700,
                            parents=True,
                            exist_ok=True,
                        )
                        continue

                    target.parent.mkdir(
                        mode=0o700,
                        parents=True,
                        exist_ok=True,
                    )

                    with z.open(item, "r") as source:
                        fd = os.open(
                            target,
                            os.O_WRONLY | os.O_CREAT |
                            os.O_EXCL | os.O_NOFOLLOW,
                            0o600,
                        )

                        with os.fdopen(fd, "wb") as output:
                            actual = 0

                            while True:
                                chunk = source.read(65536)
                                if not chunk:
                                    break

                                actual += len(chunk)
                                extracted += len(chunk)

                                if (
                                    actual > item.file_size
                                    or extracted > MAX_TOTAL
                                ):
                                    raise ValueError(
                                        "Extracted size exceeds limit"
                                    )

                                output.write(chunk)

                            if actual != item.file_size:
                                raise ValueError(
                                    "Archive entry size mismatch"
                                )

                # Atomic installation; never replace an existing
                # target, including an empty directory or symlink.
                set_public_permissions(stage, public_web)
                install_no_replace(
                    root_fd, stage.name, args.destination
                )

                stage = None
                print("SUCCESS: ZIP extracted without overwrite")

    finally:
        if stage is not None:
            shutil.rmtree(stage)
        os.close(root_fd)


if __name__ == "__main__":
    main()
