#!/usr/bin/env python3
"""PlazaPanel 0.9.37: bounded, read-only directory snapshots."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from collections import deque
from pathlib import Path

REGISTRY = Path("/etc/plazapanel/website-registry.json")
BROKER = "/opt/plazapanel/file_broker.py"
PRIVATE = Path("/var/lib/plazapanel/listings")
PUBLIC = Path("/var/lib/plazapanel/public-listings")

MAX_DEPTH = 4
MAX_DIRECTORIES = 60


def filename(domain_id, directory):
    if not directory:
        return f"{domain_id}.json"
    digest = hashlib.sha256(directory.encode()).hexdigest()
    return f"{domain_id}-{digest}.json"


def safe_name(name):
    return (
        isinstance(name, str)
        and 0 < len(name) <= 255
        and name not in (".", "..")
        and "/" not in name
        and "\\" not in name
        and "\x00" not in name
    )


def atomic_write(directory, name, payload, group):
    fd, temp = tempfile.mkstemp(prefix=".plaza-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=True)
            stream.write("\n")

        os.chown(temp, 0, group)
        os.chmod(temp, 0o640 if group else 0o600)
        os.replace(temp, directory / name)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def main():
    if os.geteuid() != 0:
        raise SystemExit("Root execution required.")

    info = REGISTRY.stat()
    if info.st_uid != 0 or info.st_mode & 0o077:
        raise SystemExit("Unsafe registry permissions.")

    registry = json.loads(REGISTRY.read_text())
    if registry.get("version") != 1:
        raise SystemExit("Unsupported registry.")

    sites = registry.get("sites")
    if isinstance(sites, list) and not sites:
        # Legacy empty form: see provision_file_sockets.
        sites = {}

    if not isinstance(sites, dict):
        raise SystemExit("Invalid registry.")

    import grp
    ispconfig_gid = grp.getgrnam("ispconfig").gr_gid

    PRIVATE.mkdir(parents=True, exist_ok=True)
    os.chown(PRIVATE, 0, 0)
    os.chmod(PRIVATE, 0o700)

    PUBLIC.mkdir(parents=True, exist_ok=True)
    os.chown(PUBLIC, 0, ispconfig_gid)
    os.chmod(PUBLIC, 0o750)

    count = 0

    for domain_id in sites:
        if not re.fullmatch(r"[1-9][0-9]*", domain_id):
            continue

        queue = deque([("", 0)])
        visited = set()
        published_names = set()
        complete = True

        while queue and len(visited) < MAX_DIRECTORIES:
            directory, depth = queue.popleft()

            if directory in visited:
                continue
            visited.add(directory)

            args = ["/usr/bin/python3", BROKER, domain_id]
            if directory:
                args.append(directory)

            try:
                result = subprocess.run(
                    args, capture_output=True, text=True,
                    timeout=15, check=False
                )
                if result.returncode != 0:
                    continue

                data = json.loads(result.stdout)
                if data.get("ok") is not True:
                    continue

                entries = data.get("entries")
                if not isinstance(entries, list):
                    continue

                clean = []
                for entry in entries[:200]:
                    if not isinstance(entry, dict):
                        continue

                    name = entry.get("name")
                    kind = entry.get("type")
                    size = entry.get("size")

                    if not safe_name(name):
                        continue
                    if kind not in ("file", "directory"):
                        continue
                    if size is not None and (
                        type(size) is not int or size < 0
                    ):
                        continue

                    if kind == "directory" and depth < MAX_DEPTH:
                        child = directory + "/" + name if directory else name
                        queue.append((child, depth + 1))

                    clean.append({
                        "name": name,
                        "type": kind,
                        "size": size if kind == "file" else None
                    })

                payload = {
                    "domain_id": int(domain_id),
                    "directory": directory,
                    "generated_at": int(time.time()),
                    "entries": clean,
                    "truncated": bool(data.get("truncated", False))
                }

                name = filename(domain_id, directory)
                atomic_write(PRIVATE, name, payload, 0)
                atomic_write(PUBLIC, name, payload, ispconfig_gid)

                published_names.add(name)
                count += 1

            except (OSError, ValueError, subprocess.TimeoutExpired):
                complete = False
                continue

        if queue:
            complete = False

        # Remove obsolete snapshots for this website. If traversal
        # encountered errors, retain only the snapshots just published.
        for old in PUBLIC.iterdir():
            if (
                re.fullmatch(
                    rf"{re.escape(domain_id)}(?:-[a-f0-9]{{64}})?\.json",
                    old.name
                )
                and old.name not in published_names
                and old.is_file()
                and not old.is_symlink()
            ):
                old.unlink()

        print(
            f"Domain {domain_id}: {len(published_names)} directories; "
            f"{'bounded/incomplete' if not complete else 'published'}"
        )

    print(f"Published {count} directory snapshots.")


if __name__ == "__main__":
    main()
