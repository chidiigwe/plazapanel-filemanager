#!/usr/bin/env python3
"""Provision per-website Django ZIP extraction sockets.

Root-only. Preview by default; --apply installs missing units.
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
from provision_django_sockets import check_workspace

UNIT_DIR = Path("/etc/systemd/system")
WORKER = Path("/opt/plazapanel/site_extract_socket.py")
EXTRACTOR = Path("/opt/plazapanel/site_extract_zip.py")


def make_units(user, group, workspace):
    base = f"plazapanel-django-extract-{user}"
    socket_name = base + ".socket"
    service_name = base + "@.service"

    socket_content = f"""[Unit]
Description=PlazaPanel Django extraction socket - {user}

[Socket]
ListenStream=/run/{base}.sock
SocketUser=root
SocketGroup=ispconfig
SocketMode=0660
Accept=yes
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
"""

    service_content = f"""[Unit]
Description=PlazaPanel Django extraction - {user}

[Service]
Type=simple
User={user}
Group={group}
ExecStart=/usr/bin/python3 -B {WORKER} {workspace}
StandardInput=socket
StandardOutput=inherit
StandardError=journal
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths={workspace}
RestrictAddressFamilies=AF_UNIX
CapabilityBoundingSet=
UMask=0077
TimeoutStartSec=1000
RuntimeMaxSec=1000
"""

    return socket_name, service_name, socket_content, service_content


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    if os.geteuid() != 0:
        parser.error("Root privileges required")

    for worker in (WORKER, EXTRACTOR):
        check_regular_root_file(worker)

    registry = load_registry()
    planned = []

    for key, site in sorted(
        registry["sites"].items(),
        key=lambda item: int(item[0]),
    ):
        user, group, web_root = validate_site(
            key, site, registry["server_id"]
        )

        workspace = Path(web_root) / "django"

        if not check_workspace(workspace, user, group):
            print(f"SKIPPED: {user} - Django not enabled")
            continue

        socket_name, service_name, socket_data, service_data = (
            make_units(user, group, workspace)
        )

        socket_file = UNIT_DIR / socket_name
        service_file = UNIT_DIR / service_name

        exists_socket = (
            socket_file.exists() or socket_file.is_symlink()
        )
        exists_service = (
            service_file.exists() or service_file.is_symlink()
        )

        if exists_socket != exists_service:
            raise RuntimeError(
                f"Incomplete extraction service: {user}"
            )

        if exists_socket:
            print(f"EXISTING: {user}")
            continue

        print(f"NEW: {user}:{group} -> {workspace}")

        planned.append((
            socket_name,
            socket_file,
            service_file,
            socket_data,
            service_data,
        ))

    if not args.apply:
        print(f"PREVIEW: {len(planned)} extraction sockets")
        return

    for name, socket_file, service_file, \
            socket_data, service_data in planned:

        write_new_unit(service_file, service_data)
        write_new_unit(socket_file, socket_data)
        print(f"CREATED: {name}")

    if planned:
        subprocess.run(
            ["systemctl", "daemon-reload"],
            check=True,
        )

        for name, *_ in planned:
            subprocess.run(
                ["systemctl", "enable", "--now", name],
                check=True,
            )
            print(f"ENABLED: {name}")


if __name__ == "__main__":
    main()
