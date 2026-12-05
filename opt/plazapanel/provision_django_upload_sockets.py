#!/usr/bin/env python3
"""Provision isolated Django upload sockets for enabled websites.

Root-only administrative CLI.
Preview by default. Existing units are never overwritten.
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
WORKER = Path("/opt/plazapanel/site_upload.py")


def make_units(user, group, workspace):
    base = f"plazapanel-django-upload-{user}"
    socket_name = f"{base}.socket"
    service_name = f"{base}@.service"
    socket_path = f"/run/{base}.sock"

    socket_content = f"""[Unit]
Description=PlazaPanel Django upload socket - {user}

[Socket]
ListenStream={socket_path}
SocketUser=root
SocketGroup=ispconfig
SocketMode=0660
Accept=yes
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
"""

    service_content = f"""[Unit]
Description=PlazaPanel Django upload connection - {user}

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
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Create and activate missing upload sockets",
    )
    args = parser.parse_args()

    if os.geteuid() != 0:
        parser.error("Root privileges required")

    check_regular_root_file(WORKER)

    registry = load_registry()
    server_id = registry["server_id"]
    sites = registry["sites"]

    if len(sites) > 10000:
        raise RuntimeError("Registry exceeds website limit")

    planned = []
    users = set()

    for key, site in sorted(
        sites.items(),
        key=lambda item: int(item[0]),
    ):
        user, group, web_root = validate_site(
            key, site, server_id
        )

        if user in users:
            raise RuntimeError("Duplicate website user")
        users.add(user)

        workspace = Path(web_root) / "django"

        if not check_workspace(workspace, user, group):
            print(f"SKIPPED: domain {key} - Django not enabled")
            continue

        socket_name, service_name, socket_data, service_data = (
            make_units(user, group, workspace)
        )

        socket_file = UNIT_DIR / socket_name
        service_file = UNIT_DIR / service_name

        socket_exists = (
            socket_file.exists() or socket_file.is_symlink()
        )
        service_exists = (
            service_file.exists() or service_file.is_symlink()
        )

        if socket_exists != service_exists:
            raise RuntimeError(
                f"Incomplete Django upload service pair: {user}"
            )

        if socket_exists:
            print(f"EXISTING: domain {key}, {user}")
            continue

        print(
            f"NEW: domain {key}, "
            f"{user}:{group}, {workspace}"
        )

        planned.append((
            socket_name,
            socket_file,
            service_file,
            socket_data,
            service_data,
        ))

    if not args.apply:
        print(f"PREVIEW: {len(planned)} new upload socket(s)")
        return

    for socket_name, socket_file, service_file, \
            socket_data, service_data in planned:

        write_new_unit(service_file, service_data)
        write_new_unit(socket_file, socket_data)

        print(f"CREATED: {socket_name}")

    if planned:
        subprocess.run(
            ["systemctl", "daemon-reload"],
            check=True,
        )

        for socket_name, *_ in planned:
            subprocess.run(
                ["systemctl", "enable", "--now", socket_name],
                check=True,
            )
            print(f"ENABLED: {socket_name}")

    print(f"COMPLETE: {len(planned)} upload socket(s) created")


if __name__ == "__main__":
    main()
