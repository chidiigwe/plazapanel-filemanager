#!/usr/bin/env python3
"""PlazaPanel: provision missing read-only website socket services.

Root-only administrative CLI. Preview by default.
Does not modify or remove existing systemd units.
"""

import argparse
import grp
import json
import os
import pwd
import re
import stat
import subprocess
import sys
from pathlib import Path

REGISTRY_DIR = Path("/etc/plazapanel")
REGISTRY = REGISTRY_DIR / "website-registry.json"
UNIT_DIR = Path("/etc/systemd/system")
WORKER = Path("/opt/plazapanel/site_socket.py")
FILE_WORKER = Path("/opt/plazapanel/file_worker.py")

USER_PATTERN = re.compile(r"web[1-9][0-9]*\Z")
GROUP_PATTERN = re.compile(r"client[1-9][0-9]*\Z")
ROOT_PATTERN = re.compile(
    r"/var/www/clients/(client[1-9][0-9]*)/"
    r"(web[1-9][0-9]*)\Z"
)


def require_root():
    if os.geteuid() != 0:
        raise RuntimeError("Root execution required")


def check_regular_root_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise RuntimeError(f"Not a regular file: {path}")
    if info.st_uid != 0:
        raise RuntimeError(f"Not root-owned: {path}")
    if info.st_mode & 0o022:
        raise RuntimeError(f"Group/other writable: {path}")


def load_registry():
    info = REGISTRY_DIR.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0:
        raise RuntimeError("Unsafe registry directory")
    if info.st_mode & 0o077:
        raise RuntimeError("Registry directory too permissive")

    check_regular_root_file(REGISTRY)

    info = REGISTRY.lstat()
    if info.st_mode & 0o077:
        raise RuntimeError("Registry must be private")

    with REGISTRY.open(encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, dict) or data.get("version") != 1:
        raise RuntimeError("Unsupported registry format")

    if type(data.get("server_id")) is not int:
        raise RuntimeError("Missing registry server ID")

    sites = data.get("sites")
    if isinstance(sites, list) and not sites:
        # Registries written before 0.9.37 encoded zero websites as a
        # JSON array; accept that legacy empty form as an empty map.
        sites = data["sites"] = {}

    if not isinstance(sites, dict):
        raise RuntimeError("Invalid registry sites")

    return data


def validate_site(key, site, server_id):
    if not isinstance(site, dict):
        raise RuntimeError("Invalid website entry")

    user = site.get("user")
    group = site.get("group")
    root = site.get("root")
    domain_id = site.get("domain_id")

    if (
        not isinstance(user, str)
        or not USER_PATTERN.fullmatch(user)
        or not isinstance(group, str)
        or not GROUP_PATTERN.fullmatch(group)
        or not isinstance(root, str)
        or type(domain_id) is not int
        or domain_id < 1
        or key != str(domain_id)
        or site.get("server_id") != server_id
    ):
        raise RuntimeError(f"Invalid website identity: {key}")

    match = ROOT_PATTERN.fullmatch(root)
    if not match:
        raise RuntimeError(f"Invalid website root: {key}")

    if match.group(1) != group or match.group(2) != user:
        raise RuntimeError(f"Website identity mismatch: {key}")

    account = pwd.getpwnam(user)
    group_info = grp.getgrnam(group)

    if account.pw_uid == 0 or group_info.gr_gid == 0:
        raise RuntimeError(f"Privileged website identity: {key}")

    root_path = Path(root)
    info = root_path.lstat()

    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeError(f"Unsafe website directory: {key}")

    # The site root is ISPConfig-owned (root). Anchor identity on
    # the web/ docroot inside it, owned by the website's user.
    if info.st_uid != 0 or info.st_gid != 0:
        raise RuntimeError(f"Website root is not ISPConfig-owned: {key}")

    if root_path.resolve(strict=True) != root_path:
        raise RuntimeError(f"Website root is redirected: {key}")

    web_path = root_path / "web"
    web_info = web_path.lstat()

    if (
        not stat.S_ISDIR(web_info.st_mode)
        or web_info.st_uid != account.pw_uid
        or web_info.st_gid != group_info.gr_gid
        or web_path.resolve(strict=True) != web_path
    ):
        raise RuntimeError(f"Website docroot mismatch: {key}")

    return user, group, root


def unit_contents(user, group, root):
    socket_name = f"plazapanel-file-{user}.socket"
    socket_path = f"/run/plazapanel-file-{user}.sock"

    socket_content = f"""[Unit]
Description=PlazaPanel File Manager socket - {user}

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
Description=PlazaPanel read-only File Manager - {user}

[Service]
Type=simple
User={user}
Group={group}
ExecStart=/usr/bin/python3 {WORKER} {root}
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths={root}
ProtectHome=true
RestrictAddressFamilies=AF_UNIX
CapabilityBoundingSet=
UMask=0077
"""

    return socket_name, socket_content, service_content


def write_new_unit(path, content):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(path, flags, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply", action="store_true",
        help="Create missing units and enable their sockets"
    )
    args = parser.parse_args()

    require_root()

    for path in (WORKER, FILE_WORKER):
        check_regular_root_file(path)

    data = load_registry()
    server_id = data["server_id"]
    sites = data["sites"]

    if len(sites) > 10000:
        raise RuntimeError("Registry exceeds website limit")

    planned = []
    seen_users = set()

    for key, site in sorted(
        sites.items(), key=lambda item: int(item[0])
    ):
        user, group, root = validate_site(key, site, server_id)

        if user in seen_users:
            raise RuntimeError(f"Duplicate website Linux user: {user}")
        seen_users.add(user)

        socket_name, socket_content, service_content = \
            unit_contents(user, group, root)

        socket_file = UNIT_DIR / socket_name
        service_file = UNIT_DIR / f"plazapanel-file-{user}.service"

        socket_exists = socket_file.exists() or socket_file.is_symlink()
        service_exists = service_file.exists() or service_file.is_symlink()

        if socket_exists != service_exists:
            raise RuntimeError(f"Incomplete existing unit pair: {user}")

        if socket_exists:
            print(f"EXISTING: {user} (left unchanged)")
            continue

        print(f"NEW: domain {key}, {user}:{group}, {root}")

        planned.append(
            (socket_name, socket_file, service_file,
             socket_content, service_content)
        )

    if not args.apply:
        print(f"PREVIEW: {len(planned)} new website service(s)")
        return

    for socket_name, socket_file, service_file, \
            socket_content, service_content in planned:

        write_new_unit(service_file, service_content)
        write_new_unit(socket_file, socket_content)
        print(f"CREATED: {socket_name}")

    if planned:
        subprocess.run(
            ["systemctl", "daemon-reload"], check=True
        )

        # One batched enable: a single `systemctl enable --now` on
        # panel takes ~10s, so one call per socket blows the
        # reconcile timeout on a 23-site target.
        socket_names = [socket_name for socket_name, *_ in planned]
        subprocess.run(
            ["systemctl", "enable", "--now", *socket_names],
            check=True,
        )
        for socket_name in socket_names:
            print(f"ENABLED: {socket_name}")

    print(f"COMPLETE: {len(planned)} new service(s)")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError,
            subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
