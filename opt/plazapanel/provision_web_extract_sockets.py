#!/usr/bin/env python3
"""Provision isolated public-web ZIP extraction sockets.

Preview by default. Root-only; --apply creates missing services.
Existing services are preserved.
"""

import argparse
import os
import subprocess
from pathlib import Path

from provision_file_sockets import (
    load_registry,
    validate_site,
    check_regular_root_file,
    write_new_unit,
)
from provision_django_extract_sockets import make_units

UNIT_DIR = Path("/etc/systemd/system")
WORKER = Path("/opt/plazapanel/site_extract_socket.py")
EXTRACTOR = Path("/opt/plazapanel/site_extract_zip.py")


def public_units(user, group, root):
    # Public-web extraction stays rooted at the web/ docroot, not
    # the site root: the registry root is now the site root.
    name, service, socket_data, service_data = make_units(
        user, group, Path(root) / "web"
    )

    # Reuse the tested extraction service template,
    # with separate public-web socket names.
    old = f"plazapanel-django-extract-{user}"
    new = f"plazapanel-extract-{user}"

    name = name.replace(old, new)
    service = service.replace(old, new)

    socket_data = socket_data.replace(old, new)
    service_data = service_data.replace(old, new)

    socket_data = socket_data.replace(
        "Django extraction", "website extraction"
    )
    service_data = service_data.replace(
        "Django extraction", "website extraction"
    )

    return name, service, socket_data, service_data


def root_units(user, group, root):
    # Site-root extraction (toolbar fix, Dec 2026): the same
    # extraction worker, rooted at the site root instead of web/.
    # Its path-aware executable policy still refuses archives
    # containing scripts when the target directory is inside web/.
    name, service, socket_data, service_data = make_units(
        user, group, Path(root)
    )

    # Reuse the tested extraction service template,
    # with separate site-root socket names.
    old = f"plazapanel-django-extract-{user}"
    new = f"plazapanel-root-extract-{user}"

    name = name.replace(old, new)
    service = service.replace(old, new)

    socket_data = socket_data.replace(old, new)
    service_data = service_data.replace(old, new)

    socket_data = socket_data.replace(
        "Django extraction", "site-root extraction"
    )
    service_data = service_data.replace(
        "Django extraction", "site-root extraction"
    )

    return name, service, socket_data, service_data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    if os.geteuid() != 0:
        parser.error("Root privileges required")

    for worker in (WORKER, EXTRACTOR):
        check_regular_root_file(worker)

    registry = load_registry()
    if len(registry["sites"]) > 10000:
        raise RuntimeError("Website registry limit exceeded")

    planned = []
    seen = set()

    for key, site in sorted(
        registry["sites"].items(),
        key=lambda entry: int(entry[0])
    ):
        user, group, root = validate_site(
            key, site, registry["server_id"]
        )

        if user in seen:
            raise RuntimeError("Duplicate website Unix user")
        seen.add(user)

        name, service, socket_data, service_data = (
            public_units(user, group, root)
        )
        root_name, root_service, root_socket_data, \
            root_service_data = root_units(user, group, root)

        socket_file = UNIT_DIR / name
        service_file = UNIT_DIR / service
        root_socket_file = UNIT_DIR / root_name
        root_service_file = UNIT_DIR / root_service

        socket_exists = (
            socket_file.exists() or socket_file.is_symlink()
        )
        service_exists = (
            service_file.exists() or service_file.is_symlink()
        )
        root_socket_exists = (
            root_socket_file.exists() or root_socket_file.is_symlink()
        )
        root_service_exists = (
            root_service_file.exists() or root_service_file.is_symlink()
        )

        if socket_exists != service_exists:
            raise RuntimeError(
                f"Incomplete extraction service: {user}"
            )

        if root_socket_exists != root_service_exists:
            raise RuntimeError(
                f"Incomplete root extraction service: {user}"
            )

        if socket_exists:
            print(f"EXISTING: {user}")
        else:
            print(f"NEW: {user}:{group} -> {root}")

            planned.append((
                name, socket_file, service_file,
                socket_data, service_data
            ))

        if root_socket_exists:
            print(f"EXISTING ROOT: {user}")
        else:
            print(f"NEW ROOT: {user}:{group} -> {root}")

            planned.append((
                root_name, root_socket_file, root_service_file,
                root_socket_data, root_service_data
            ))

    if not args.apply:
        print(f"PREVIEW: {len(planned)} extraction sockets")
        return

    for name, socket_file, service_file, socket_data, service_data in planned:
        write_new_unit(service_file, service_data)
        write_new_unit(socket_file, socket_data)
        print(f"CREATED: {name}")

    if planned:
        subprocess.run(
            ["systemctl", "daemon-reload"], check=True
        )

        # One batched enable: a single `systemctl enable --now` on
        # panel takes ~10s, so one call per socket blows the
        # reconcile timeout on a 23-site target.
        names = [name for name, *_ in planned]
        subprocess.run(
            ["systemctl", "enable", "--now", *names], check=True
        )
        for name in names:
            print(f"ENABLED: {name}")


if __name__ == "__main__":
    main()
