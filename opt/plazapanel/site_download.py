import base64
import os
import stat

MAX_DOWNLOAD = 8 * 1024 * 1024


def read_site_download(root, directory, filename):
    if not isinstance(directory, str) or not isinstance(filename, str):
        raise ValueError("Invalid download request")

    if len(directory) > 2048 or len(filename) > 255:
        raise ValueError("Invalid path length")

    if filename in ("", ".", "..") or "/" in filename or "\x00" in filename:
        raise ValueError("Invalid filename")

    if "\\" in filename:
        raise ValueError("Invalid filename")

    if directory in ("", "."):
        parts = []
    else:
        parts = directory.split("/")
        if any(p in ("", ".", "..") or "\\" in p or "\x00" in p
               for p in parts):
            raise ValueError("Invalid directory")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)

    try:
        for part in parts:
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd

        file_fd = os.open(
            filename,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=fd
        )

        try:
            info = os.fstat(file_fd)

            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Only regular files can be downloaded")

            if info.st_uid != os.geteuid() or info.st_nlink != 1:
                raise ValueError("File ownership check failed")

            if info.st_size > MAX_DOWNLOAD:
                raise ValueError("File exceeds download limit")

            data = bytearray()

            while len(data) <= MAX_DOWNLOAD:
                chunk = os.read(file_fd, min(
                    65536, MAX_DOWNLOAD + 1 - len(data)
                ))
                if not chunk:
                    break
                data.extend(chunk)

            if len(data) > MAX_DOWNLOAD:
                raise ValueError("File exceeds download limit")

            return {
                "ok": True,
                "filename": filename,
                "size": len(data),
                "content": base64.b64encode(data).decode("ascii")
            }
        finally:
            os.close(file_fd)
    finally:
        os.close(fd)
