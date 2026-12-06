#!/usr/bin/env python3
"""PlazaPanel standard website service provisioning.

Root-only. Preview by default.
Initializes private Trash storage and missing upload services.
Existing systemd units are never overwritten.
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

UNITS = Path("/etc/systemd/system")
UPLOAD_WORKER = Path("/opt/plazapanel/site_upload.py")


def parent_writable_by_others(site_dir, user):
    """True when anyone besides root and the site user can write here.

    The site root carries a POSIX ACL whose mask sets the group-write
    mode bit even though the owning group itself is read-only, so raw
    mode bits alone cannot answer this. Inspect the effective ACL.
    Fail closed when the ACL cannot be inspected.
    """
    if site_dir.lstat().st_mode & 0o002:
        return True

    try:
        result = subprocess.run(
            ["getfacl", "-p", "--omit-header", str(site_dir)],
            capture_output=True, text=True, timeout=10, check=True,
        )
    except FileNotFoundError:
        # getfacl is not installed (stock panel has no acl package):
        # without ACL tooling the mode bits are the whole story.
        # Other-write was already ruled out above; group-write is
        # the remaining risk.
        return bool(site_dir.lstat().st_mode & 0o020)
    except (OSError, subprocess.SubprocessError):
        return True

    for line in result.stdout.splitlines():
        if line.startswith("group::"):
            if "w" in line.split(":", 2)[2]:
                return True
        elif line.startswith("user:") and not line.startswith("user::"):
            fields = line.split(":")
            if len(fields) >= 3 and fields[1] != user and "w" in fields[2]:
                return True
        elif line.startswith("group:") and not line.startswith("group::"):
            fields = line.split(":")
            if len(fields) >= 3 and "w" in fields[2]:
                return True

    return False


def validate_trash(site_dir, user, group):
    """Validate existing Trash or identify safe new storage."""
    trash = site_dir / ".plazapanel-trash"

    uid = pwd.getpwnam(user).pw_uid
    gid = grp.getgrnam(group).gr_gid

    parent = site_dir.lstat()

    if (
        not stat.S_ISDIR(parent.st_mode)
        or parent.st_uid != 0
        or parent_writable_by_others(site_dir, user)
        or site_dir.resolve(strict=True) != site_dir
    ):
        raise RuntimeError(
            f"Unsafe website parent directory: {site_dir}"
        )

    try:
        info = trash.lstat()
    except FileNotFoundError:
        return trash, uid, gid, False

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != uid
        or info.st_gid != gid
        or stat.S_IMODE(info.st_mode) != 0o700
        or trash.resolve(strict=True) != trash
    ):
        raise RuntimeError(
            f"Unsafe existing Trash directory: {trash}"
        )

    return trash, uid, gid, True


def create_trash(trash, uid, gid):
    # Never change ownership of an existing directory.
    os.mkdir(trash, 0o700)
    os.chown(trash, uid, gid)
    os.chmod(trash, 0o700)


def home_acl_state(site_dir, user):
    """State of the site user's access to the site's own home/.

    Returns 'OK' when the site user already has read+traverse on
    home/ (or owns it), 'MISSING' when there is no home/
    directory, and 'NEEDS-ACL' otherwise. Fail closed
    (NEEDS-ACL) when the ACL cannot be inspected.
    """
    home = site_dir / "home"
    try:
        info = home.lstat()
    except OSError:
        return "MISSING"
    if not stat.S_ISDIR(info.st_mode):
        return "MISSING"
    uid = pwd.getpwnam(user).pw_uid
    if info.st_uid == uid:
        return "OK"
    if info.st_uid != 0:
        # Not root-owned: unexpected layout, do not touch it.
        return "MISSING"
    try:
        result = subprocess.run(
            ["getfacl", "-p", "--omit-header", str(home)],
            capture_output=True, text=True, timeout=10, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return "NEEDS-ACL"
    for line in result.stdout.splitlines():
        if line.startswith("user:" + user + ":"):
            fields = line.split(":")
            if len(fields) >= 3 and "r" in fields[2] and "x" in fields[2]:
                return "OK"
    return "NEEDS-ACL"


def ensure_home_acl(site_dir, user):
    """Grant the site user read+traverse on the site's own home/.

    home/ is root-owned by ISPConfig design; the file-manager
    worker runs as the site user and needs read+traverse to list
    home/ and enter the site's own shell-user homes under it.
    Only r-x is granted, and only to this site's own user: home/
    itself stays non-writable, and a sibling site's user gets
    nothing (no entry for them, and other-access stays traverse
    only). Never changes ownership or the mode bits.
    """
    home = site_dir / "home"
    try:
        subprocess.run(
            ["setfacl", "-m", "u:" + user + ":r-x", str(home)],
            check=True, timeout=10,
        )
    except FileNotFoundError:
        raise RuntimeError(
            "setfacl not found: install the acl package to grant "
            "home/ access"
        )


def make_upload_units(user, group, web_root):
    base = f"plazapanel-upload-{user}"
    socket_name = base + ".socket"
    service_name = base + "@.service"

    socket_data = f"""[Unit]
Description=PlazaPanel website upload socket - {user}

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

    service_data = f"""[Unit]
Description=PlazaPanel website upload - {user}

[Service]
Type=simple
User={user}
Group={group}
ExecStart=/usr/bin/python3 -B {UPLOAD_WORKER} {web_root}
StandardInput=socket
StandardOutput=inherit
StandardError=journal
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths={web_root}
RestrictAddressFamilies=AF_UNIX
CapabilityBoundingSet=
UMask=0077
TimeoutStartSec=1000
RuntimeMaxSec=1000
"""

    return (
        socket_name,
        service_name,
        socket_data,
        service_data,
    )


def make_root_upload_units(user, group, site_root):
    """Site-root upload socket pair (toolbar fix, Dec 2026).

    Same worker as the public-web upload socket, rooted at the
    site root instead of web/. The worker's path-aware executable
    policy (see upload_policy.py) still refuses script uploads
    whose target directory is inside web/; only the root is new.
    """
    base = f"plazapanel-root-upload-{user}"
    socket_name = base + ".socket"
    service_name = base + "@.service"

    socket_data = f"""[Unit]
Description=PlazaPanel site-root upload socket - {user}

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

    service_data = f"""[Unit]
Description=PlazaPanel site-root upload - {user}

[Service]
Type=simple
User={user}
Group={group}
ExecStart=/usr/bin/python3 -B {UPLOAD_WORKER} {site_root}
StandardInput=socket
StandardOutput=inherit
StandardError=journal
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths={site_root}
RestrictAddressFamilies=AF_UNIX
CapabilityBoundingSet=
UMask=0077
TimeoutStartSec=1000
RuntimeMaxSec=1000
"""

    return (
        socket_name,
        service_name,
        socket_data,
        service_data,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Provision missing standard website services",
    )
    args = parser.parse_args()

    if os.geteuid() != 0:
        parser.error("Root privileges required")

    check_regular_root_file(UPLOAD_WORKER)

    registry = load_registry()

    if len(registry["sites"]) > 10000:
        raise RuntimeError("Website registry limit exceeded")

    planned = []
    seen_users = set()

    # Validate all sites before making changes.
    for key, site in sorted(
        registry["sites"].items(),
        key=lambda item: int(item[0]),
    ):
        user, group, web_root = validate_site(
            key, site, registry["server_id"]
        )

        if user in seen_users:
            raise RuntimeError(
                f"Duplicate website Unix account: {user}"
            )
        seen_users.add(user)

        site_dir = Path(web_root)

        trash, uid, gid, trash_exists = validate_trash(
            site_dir, user, group
        )

        # The registry root is the site root; the public-web
        # upload worker stays rooted at web/ inside it. (Before
        # this fix the site root was passed here, which would have
        # rooted a new site's plain upload socket at the site root.)
        socket_name, service_name, socket_data, service_data = (
            make_upload_units(user, group, str(Path(web_root) / "web"))
        )

        socket_file = UNITS / socket_name
        service_file = UNITS / service_name

        socket_exists = (
            socket_file.exists() or socket_file.is_symlink()
        )
        service_exists = (
            service_file.exists() or service_file.is_symlink()
        )

        if socket_exists != service_exists:
            raise RuntimeError(
                f"Incomplete upload unit pair: {user}"
            )

        root_socket_name, root_service_name, root_socket_data, \
            root_service_data = make_root_upload_units(
                user, group, web_root
            )

        root_socket_file = UNITS / root_socket_name
        root_service_file = UNITS / root_service_name

        root_socket_exists = (
            root_socket_file.exists() or root_socket_file.is_symlink()
        )
        root_service_exists = (
            root_service_file.exists() or root_service_file.is_symlink()
        )

        if root_socket_exists != root_service_exists:
            raise RuntimeError(
                f"Incomplete root upload unit pair: {user}"
            )

        print(f"WEBSITE: {key} ({user}:{group})")
        print(
            "  Trash:",
            "EXISTING" if trash_exists else "NEW",
            trash,
        )
        home_acl = home_acl_state(site_dir, user)
        print("  Home:", home_acl, site_dir / "home")
        print(
            "  Upload:",
            "EXISTING" if socket_exists else "NEW",
            socket_name,
        )
        print(
            "  Root upload:",
            "EXISTING" if root_socket_exists else "NEW",
            root_socket_name,
        )

        planned.append((
            trash, uid, gid, trash_exists,
            socket_name, socket_file, service_file,
            socket_data, service_data, socket_exists,
            root_socket_name, root_socket_file, root_service_file,
            root_socket_data, root_service_data, root_socket_exists,
            site_dir, user, home_acl,
        ))

    if not args.apply:
        print("PREVIEW COMPLETE: no changes made")
        return

    new_sockets = []

    for (
        trash, uid, gid, trash_exists,
        socket_name, socket_file, service_file,
        socket_data, service_data, socket_exists,
        root_socket_name, root_socket_file, root_service_file,
        root_socket_data, root_service_data, root_socket_exists,
        site_dir, user, home_acl,
    ) in planned:

        if not trash_exists:
            create_trash(trash, uid, gid)
            print(f"CREATED TRASH: {trash}")

        if home_acl == "NEEDS-ACL":
            ensure_home_acl(site_dir, user)
            print(f"GRANTED HOME READ: {site_dir / 'home'} for {user}")

        if not socket_exists:
            write_new_unit(service_file, service_data)
            write_new_unit(socket_file, socket_data)

            new_sockets.append(socket_name)
            print(f"CREATED UPLOAD: {socket_name}")

        if not root_socket_exists:
            write_new_unit(root_service_file, root_service_data)
            write_new_unit(root_socket_file, root_socket_data)

            new_sockets.append(root_socket_name)
            print(f"CREATED ROOT UPLOAD: {root_socket_name}")

    if new_sockets:
        subprocess.run(
            ["systemctl", "daemon-reload"],
            check=True,
        )

        # One batched enable: a single `systemctl enable --now` on
        # panel takes ~10s, so one call per socket blows the
        # reconcile timeout on a 23-site target.
        subprocess.run(
            ["systemctl", "enable", "--now", *new_sockets],
            check=True,
        )
        for socket_name in new_sockets:
            print(f"ENABLED: {socket_name}")

    print("STANDARD WEBSITE PROVISIONING COMPLETE")


if __name__ == "__main__":
    main()
