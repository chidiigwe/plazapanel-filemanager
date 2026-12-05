#!/usr/bin/env python3
"""Provision separate Django File Manager sockets for enabled websites.

Uses the existing root-owned PlazaPanel website registry.
Preview by default. Never overwrites existing systemd units.
"""

import argparse
import grp
import os
import pwd
import stat
import subprocess
from pathlib import Path

from provision_file_sockets import (
    load_registry,
    validate_site,
    check_regular_root_file,
    write_new_unit,
)

UNIT_DIR = Path("/etc/systemd/system")
WORKER = Path("/opt/plazapanel/site_socket.py")
FILE_WORKER = Path("/opt/plazapanel/file_worker.py")


def check_workspace(path, user, group):
    """Accept only an existing, correctly owned Django directory."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False

    uid = pwd.getpwnam(user).pw_uid
    gid = grp.getgrnam(group).gr_gid

    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeError(f"Unsafe Django workspace: {path}")

    if info.st_uid != uid or info.st_gid != gid:
        raise RuntimeError(f"Wrong Django workspace ownership: {path}")

    if info.st_mode & 0o022:
        raise RuntimeError(f"Unsafe Django workspace permissions: {path}")

    if path.resolve(strict=True) != path:
        raise RuntimeError(f"Redirected Django workspace: {path}")

    return True


def ensure_trash(workspace, user, group):
    """Create the Django workspace trash directory when missing.

    Mirrors provision_standard_sites.create_trash: the trash
    directory must be 0700 and owned by the website user, or the
    Django file socket's trash operations fail -- site_trash.open_trash
    opens <workspace>/.plazapanel-trash unconditionally, and the
    Django provisioner never created one. Never changes the ownership
    of an existing directory.
    """
    trash = workspace / ".plazapanel-trash"
    uid = pwd.getpwnam(user).pw_uid
    gid = grp.getgrnam(group).gr_gid

    try:
        info = trash.lstat()
    except FileNotFoundError:
        os.mkdir(trash, 0o700)
        os.chown(trash, uid, gid)
        os.chmod(trash, 0o700)
        return "CREATED"

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != uid
        or info.st_gid != gid
        or stat.S_IMODE(info.st_mode) != 0o700
        or trash.resolve(strict=True) != trash
    ):
        raise RuntimeError(f"Unsafe Django trash directory: {trash}")

    return "EXISTING"


def make_units(user, group, workspace):
    socket_name = f"plazapanel-django-{user}.socket"
    service_name = f"plazapanel-django-{user}.service"
    socket_path = f"/run/plazapanel-django-{user}.sock"

    socket_content = f"""[Unit]
Description=PlazaPanel Django File Manager socket - {user}

[Socket]
ListenStream={socket_path}
SocketUser=root
SocketGroup=ispconfig
SocketMode=0660
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
"""

    service_content = f"""[Unit]
Description=PlazaPanel Django File Manager - {user}

[Service]
Type=simple
User={user}
Group={group}
ExecStart=/usr/bin/python3 {WORKER} {workspace}
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths={workspace.parent}
ProtectHome=true
RestrictAddressFamilies=AF_UNIX
CapabilityBoundingSet=
UMask=0077
"""

    return (
        socket_name,
        service_name,
        socket_content,
        service_content,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Install missing Django socket services"
    )
    args = parser.parse_args()

    if os.geteuid() != 0:
        raise RuntimeError("Root execution required")

    for path in (WORKER, FILE_WORKER):
        check_regular_root_file(path)

    registry = load_registry()
    server_id = registry["server_id"]
    sites = registry["sites"]

    if len(sites) > 10000:
        raise RuntimeError("Registry exceeds website limit")

    planned = []
    seen_users = set()

    for key, site in sorted(
        sites.items(),
        key=lambda item: int(item[0])
    ):
        user, group, web_root = validate_site(
            key,
            site,
            server_id
        )

        if user in seen_users:
            raise RuntimeError("Duplicate website user")
        seen_users.add(user)

        # The registry identifies the site root.
        # Its .../django child is the private workspace.
        workspace = Path(web_root) / "django"

        if not check_workspace(workspace, user, group):
            print(f"DISABLED: domain {key}, {user}")
            continue

        # Trash lives per workspace: without it the Django file
        # socket's trash operations fail (see ensure_trash).
        if args.apply:
            trash_state = ensure_trash(workspace, user, group)
            print(f"TRASH-{trash_state}: domain {key}, {user}")
        else:
            trash = workspace / ".plazapanel-trash"
            print(
                f"TRASH-{'OK' if trash.is_dir() else 'MISSING'}:"
                f" domain {key}, {user}"
            )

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
                f"Incomplete Django service pair: {user}"
            )

        if socket_exists:
            print(f"EXISTING: domain {key}, {user}")
            continue

        print(f"NEW: domain {key}, {user}:{group}, {workspace}")

        planned.append((
            socket_name,
            socket_file,
            service_file,
            socket_data,
            service_data,
        ))

    if not args.apply:
        print(f"PREVIEW: {len(planned)} new Django socket(s)")
        return

    for socket_name, socket_file, service_file, \
            socket_data, service_data in planned:

        write_new_unit(service_file, service_data)
        write_new_unit(socket_file, socket_data)

        print(f"CREATED: {socket_name}")

    if planned:
        subprocess.run(
            ["systemctl", "daemon-reload"],
            check=True
        )

        for socket_name, *_ in planned:
            subprocess.run(
                ["systemctl", "enable", "--now", socket_name],
                check=True
            )
            print(f"ENABLED: {socket_name}")

    print(f"COMPLETE: {len(planned)} new Django socket(s)")


if __name__ == "__main__":
    main()
