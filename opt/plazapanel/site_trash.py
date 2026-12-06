"""Private recoverable trash for PlazaPanel's development pilot."""

import ctypes
import errno
import json
import os
import stat
import uuid
from datetime import datetime, timedelta, timezone

# Trash expiry: items deleted more than this many days ago are
# purged automatically by the daily trash-expiry timer
# (plazapanel-trash-expiry.timer -> expire_trash.py). The
# threshold is a single constant; expiry never purges anything
# newer, and never purges an item whose deletion time is missing
# or unparseable.
TRASH_EXPIRY_DAYS = 30

DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
RENAME_NOREPLACE = 1
libc = ctypes.CDLL(None, use_errno=True)

libc.renameat2.argtypes = [
    ctypes.c_int, ctypes.c_char_p,
    ctypes.c_int, ctypes.c_char_p,
    ctypes.c_uint
]
libc.renameat2.restype = ctypes.c_int


def valid_name(name):
    return (
        isinstance(name, str)
        and 1 <= len(name.encode("utf-8")) <= 255
        and name not in (".", "..")
        and "/" not in name
        and "\\" not in name
        and "\x00" not in name
    )


def directory_parts(directory):
    if not isinstance(directory, str) or len(directory) > 2048:
        raise ValueError("Invalid directory")

    if directory in ("", "."):
        return []

    parts = directory.split("/")
    if not all(valid_name(p) for p in parts):
        raise ValueError("Invalid directory")

    return parts


def open_directory(root, parts):
    fd = os.open(root, DIR)
    try:
        info = os.fstat(fd)
        uid = os.geteuid()
        device = info.st_dev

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

        for part in parts:
            nxt = os.open(part, DIR, dir_fd=fd)
            os.close(fd)
            fd = nxt

        return fd
    except BaseException:
        os.close(fd)
        raise


def open_trash(root):
    root = os.path.abspath(root)
    path = os.path.join(root, ".plazapanel-trash")
    fd = os.open(path, DIR)
    info = os.fstat(fd)

    if (
        info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        os.close(fd)
        raise ValueError("Insecure trash directory")

    return fd


def rename_no_replace(src_fd, src, dst_fd, dst):
    result = libc.renameat2(
        src_fd, os.fsencode(src),
        dst_fd, os.fsencode(dst),
        RENAME_NOREPLACE
    )
    if result != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def metadata_filename(item_id):
    return ".meta-" + item_id + ".json"


def valid_id(item_id):
    return (
        isinstance(item_id, str)
        and len(item_id) == 32
        and all(c in "0123456789abcdef" for c in item_id)
    )


def write_metadata(fd, item_id, record):
    filename = metadata_filename(item_id)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    file_fd = os.open(filename, flags, 0o600, dir_fd=fd)

    try:
        data = json.dumps(record, ensure_ascii=True).encode("utf-8")
        if len(data) > 8192:
            raise ValueError("Metadata too large")

        with os.fdopen(file_fd, "wb", closefd=False) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(file_fd)
    except BaseException:
        os.unlink(filename, dir_fd=fd)
        raise
    finally:
        os.close(file_fd)


def read_metadata(fd, item_id):
    if not valid_id(item_id):
        raise ValueError("Invalid trash ID")

    name = metadata_filename(item_id)
    file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
    try:
        info = os.fstat(file_fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or info.st_size > 8192
        ):
            raise ValueError("Invalid trash metadata")

        raw = os.read(file_fd, 8193)
        record = json.loads(raw.decode("utf-8"))

        if not isinstance(record, dict) or record.get("id") != item_id:
            raise ValueError("Invalid trash metadata")

        if not valid_name(record.get("name")):
            raise ValueError("Invalid original filename")

        directory_parts(record.get("directory"))
        return record
    finally:
        os.close(file_fd)


def move_to_trash(root, directory, names):
    parts = directory_parts(directory)

    if not isinstance(names, list) or not 1 <= len(names) <= 50:
        raise ValueError("Invalid selection")

    if not all(valid_name(n) for n in names):
        raise ValueError("Invalid filename")

    if len(set(names)) != len(names):
        raise ValueError("Duplicate selection")

    source_fd = open_directory(root, parts)
    try:
        trash_fd = open_trash(root)
        try:
            if os.fstat(source_fd).st_dev != os.fstat(trash_fd).st_dev:
                raise ValueError("Trash must be on the same filesystem")

            # Validate all items before beginning.
            for name in names:
                info = os.stat(
                    name, dir_fd=source_fd, follow_symlinks=False
                )

                if info.st_uid != os.geteuid():
                    raise ValueError("Entry ownership mismatch")

                if not (
                    stat.S_ISREG(info.st_mode)
                    or stat.S_ISDIR(info.st_mode)
                ):
                    raise ValueError("Unsupported entry type")

                if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
                    raise ValueError("Hard-linked file not supported")

            moved = []
            for name in names:
                item_id = uuid.uuid4().hex
                destination = item_id + "__" + name

                record = {
                    "id": item_id,
                    "name": name,
                    "directory": "/".join(parts),
                    "deleted_at": datetime.now(timezone.utc).isoformat()
                }

                write_metadata(trash_fd, item_id, record)

                try:
                    rename_no_replace(
                        source_fd, name, trash_fd, destination
                    )
                except BaseException:
                    os.unlink(metadata_filename(item_id), dir_fd=trash_fd)
                    raise

                moved.append(name)

            return {
                "ok": True,
                "moved": moved,
                "count": len(moved)
            }
        finally:
            os.close(trash_fd)
    finally:
        os.close(source_fd)


def list_trash(root):
    trash_fd = open_trash(root)
    try:
        records = []

        with os.scandir(trash_fd) as entries:
            item_ids = [
                e.name[6:-5]
                for e in entries
                if e.name.startswith(".meta-")
                and e.name.endswith(".json")
                and valid_id(e.name[6:-5])
            ]

        for item_id in item_ids[:501]:
            try:
                record = read_metadata(trash_fd, item_id)
                stored = item_id + "__" + record["name"]

                info = os.stat(
                    stored, dir_fd=trash_fd, follow_symlinks=False
                )

                if info.st_uid != os.geteuid():
                    continue

                if not (
                    stat.S_ISREG(info.st_mode)
                    or stat.S_ISDIR(info.st_mode)
                ):
                    continue

                records.append({
                    "id": item_id,
                    "name": record["name"],
                    "directory": record["directory"],
                    "deleted_at": record["deleted_at"],
                    "type": "folder" if stat.S_ISDIR(info.st_mode) else "file"
                })
            except (OSError, ValueError, KeyError, TypeError):
                continue

        records.sort(key=lambda r: r["deleted_at"], reverse=True)
        return {"ok": True, "items": records[:500]}
    finally:
        os.close(trash_fd)


def restore_from_trash(root, item_id):
    if not valid_id(item_id):
        raise ValueError("Invalid trash ID")

    trash_fd = open_trash(root)
    try:
        record = read_metadata(trash_fd, item_id)
        destination_fd = open_directory(
            root, directory_parts(record["directory"])
        )

        try:
            stored = item_id + "__" + record["name"]
            info = os.stat(
                stored, dir_fd=trash_fd, follow_symlinks=False
            )

            if info.st_uid != os.geteuid():
                raise ValueError("Entry ownership mismatch")

            if not (
                stat.S_ISREG(info.st_mode)
                or stat.S_ISDIR(info.st_mode)
            ):
                raise ValueError("Unsupported entry")

            rename_no_replace(
                trash_fd, stored,
                destination_fd, record["name"]
            )

            os.unlink(metadata_filename(item_id), dir_fd=trash_fd)

            return {
                "ok": True,
                "name": record["name"],
                "directory": record["directory"]
            }
        finally:
            os.close(destination_fd)
    finally:
        os.close(trash_fd)


def _purge_entry(trash_fd, stored_name, depth, budget):
    """Permanently remove one trashed entry, recursing into folders.

    Everything happens through file descriptors rooted at the trash
    directory: no path is ever followed, symlinks and special files
    are refused rather than followed, and every entry must be owned
    by this website user. Returns (True, '') on success, or
    (False, reason) when the entry -- or anything inside it -- could
    not be removed; entries already removed before the failure stay
    removed, and the item stays in the trash so the user can retry.
    ``budget`` caps the total entries removed for one item.
    """
    if depth > 64:
        return False, "folder is nested too deeply to delete safely"
    if budget[0] <= 0:
        return False, "folder contains too many items to delete at once"

    info = os.stat(stored_name, dir_fd=trash_fd, follow_symlinks=False)

    if info.st_uid != os.geteuid():
        return False, "not owned by this website user"

    if stat.S_ISREG(info.st_mode):
        if info.st_nlink != 1:
            return False, "hard-linked file cannot be permanently deleted"
        os.unlink(stored_name, dir_fd=trash_fd)
        budget[0] -= 1
        return True, ""

    if not stat.S_ISDIR(info.st_mode):
        return False, "unsupported entry (symlink or special file)"

    dir_fd = os.open(stored_name, DIR, dir_fd=trash_fd)
    try:
        dir_info = os.fstat(dir_fd)
        if dir_info.st_uid != os.geteuid():
            return False, "not owned by this website user"

        with os.scandir(dir_fd) as entries:
            names = [entry.name for entry in entries]

        for name in names:
            ok, reason = _purge_entry(dir_fd, name, depth + 1, budget)
            if not ok:
                return False, reason
    finally:
        os.close(dir_fd)

    os.rmdir(stored_name, dir_fd=trash_fd)
    budget[0] -= 1
    return True, ""


def purge_trash_files(root, item_ids):
    """Permanently remove selected items already in private trash.

    Regular files and folders (with their contents) can both be
    purged. Symlinks, special files, hard-linked files, and entries
    not owned by this website user are refused. Partial successes
    are reported explicitly, by item name and plain reason -- never
    by internal ID.
    """
    if (
        not isinstance(item_ids, list)
        or not 1 <= len(item_ids) <= 50
        or not all(valid_id(x) for x in item_ids)
        or len(set(item_ids)) != len(item_ids)
    ):
        raise ValueError("Invalid trash selection")

    trash_fd = open_trash(root)
    deleted = []
    failed = []

    try:
        root_fd = open_directory(root, [])
        try:
            if os.fstat(root_fd).st_dev != os.fstat(trash_fd).st_dev:
                raise ValueError("Trash filesystem mismatch")
        finally:
            os.close(root_fd)

        for item_id in item_ids:
            try:
                record = read_metadata(trash_fd, item_id)
                stored_name = item_id + "__" + record["name"]
                name = record["name"]

                # The entry must still exist before anything is
                # removed; a missing entry is a failure, not a
                # silent success.
                os.stat(stored_name, dir_fd=trash_fd, follow_symlinks=False)

                ok, reason = _purge_entry(
                    trash_fd, stored_name, 0, [10000]
                )
                if not ok:
                    failed.append({
                        "id": item_id,
                        "name": name,
                        "reason": reason,
                    })
                    continue

                # Remove the metadata only once the entry itself is
                # gone. If metadata cleanup fails, the orphan metadata
                # cannot restore a missing entry.
                os.unlink(
                    metadata_filename(item_id),
                    dir_fd=trash_fd
                )
                deleted.append(item_id)

            except (OSError, ValueError, KeyError, TypeError):
                try:
                    record = read_metadata(trash_fd, item_id)
                    name = record["name"]
                except (OSError, ValueError, KeyError, TypeError):
                    name = item_id
                failed.append({
                    "id": item_id,
                    "name": name,
                    "reason": "could not be permanently deleted",
                })

        return {
            "ok": True,
            "deleted": deleted,
            "failed": failed,
            "deleted_count": len(deleted),
            "failed_count": len(failed)
        }
    finally:
        os.close(trash_fd)


def expire_trash(root, now=None):
    """Purge trash items deleted more than TRASH_EXPIRY_DAYS ago.

    Scans every trash metadata record (no listing cap, so old
    items cannot hide behind newer ones), and purges only items
    whose deleted_at parses as a UTC timestamp strictly older
    than the cutoff. Items with a missing or unparseable
    deleted_at, items not owned by this website user, and items
    newer than the cutoff are left alone and counted as skipped.
    Purging reuses purge_trash_files, so the same ownership and
    type checks apply. Returns the examined/expired/skipped
    counts plus the purge result.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now - timedelta(days=TRASH_EXPIRY_DAYS)

    trash_fd = open_trash(root)
    try:
        with os.scandir(trash_fd) as entries:
            item_ids = [
                e.name[6:-5]
                for e in entries
                if e.name.startswith(".meta-")
                and e.name.endswith(".json")
                and valid_id(e.name[6:-5])
            ]

        expired = []
        skipped = 0
        for item_id in item_ids:
            try:
                record = read_metadata(trash_fd, item_id)
                stored = item_id + "__" + record["name"]
                info = os.stat(
                    stored, dir_fd=trash_fd, follow_symlinks=False
                )
                if info.st_uid != os.geteuid():
                    skipped += 1
                    continue
                if not (
                    stat.S_ISREG(info.st_mode)
                    or stat.S_ISDIR(info.st_mode)
                ):
                    skipped += 1
                    continue
                deleted_at = record.get("deleted_at")
                if not isinstance(deleted_at, str):
                    skipped += 1
                    continue
                stamp = datetime.fromisoformat(
                    deleted_at.replace("Z", "+00:00")
                )
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
            except (OSError, ValueError, KeyError, TypeError):
                # Unparseable metadata is never purged by expiry.
                skipped += 1
                continue
            if stamp < cutoff:
                expired.append(item_id)
    finally:
        os.close(trash_fd)

    purged = []
    failed = []
    for start in range(0, len(expired), 50):
        result = purge_trash_files(root, expired[start:start + 50])
        purged.extend(result["deleted"])
        failed.extend(result["failed"])

    return {
        "ok": True,
        "examined": len(item_ids),
        "expired": len(expired),
        "skipped": skipped,
        "purged": purged,
        "failed": failed,
        "purged_count": len(purged),
        "failed_count": len(failed),
    }
