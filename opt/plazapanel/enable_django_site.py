#!/usr/bin/env python3
"""Administrator-only Django activation for an ISPConfig website.

Preview by default. --apply creates the private workspace and
provisions missing Django file-management sockets.

The website identity must match the root-owned PlazaPanel registry.
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

from provision_file_sockets import (
    load_registry,
    validate_site,
    check_regular_root_file,
)
from provision_django_site import provision
from provision_django_sockets import check_workspace


def main():
    parser = argparse.ArgumentParser(
        description="Enable Django hosting for a registered website"
    )
    parser.add_argument(
        "--website-id",
        type=int,
        required=True
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply changes; otherwise preview only"
    )
    args = parser.parse_args()

    if os.geteuid() != 0:
        parser.error("Root privileges are required")

    if not 1 <= args.website_id <= 10000000:
        parser.error("Invalid website ID")

    # Verify the deployed provisioning code is root-controlled.
    for name in (
        "provision_file_sockets.py",
        "provision_django_site.py",
        "provision_django_sockets.py",
        "site_socket.py",
        "file_worker.py",
    ):
        check_regular_root_file(
            Path("/opt/plazapanel") / name
        )

    registry = load_registry()
    key = str(args.website_id)
    site = registry["sites"].get(key)

    if site is None:
        raise RuntimeError(
            "Website is not present in the trusted registry"
        )

    user, group, web_root = validate_site(
        key, site, registry["server_id"]
    )

    match = re.fullmatch(r"client([1-9][0-9]*)", group)

    if not match:
        raise RuntimeError("Invalid website client group")

    client_id = int(match.group(1))
    workspace = Path(web_root) / "django"

    print("Website ID:", args.website_id)
    print("Unix account:", user)
    print("Unix group:", group)
    print("Web root:", web_root)
    print("Django workspace:", workspace)

    already_exists = check_workspace(
        workspace, user, group
    )

    print(
        "Workspace:",
        "already exists" if already_exists else "not created"
    )

    # The existing provisioner independently checks the
    # root-owned website directory and Unix ownership.
    provision(
        client_id,
        args.website_id,
        dry_run=not args.apply
    )

    if not args.apply:
        print("PREVIEW ONLY: no changes made")
        return

    # Confirm that the directory is safe before installing
    # services. The provisioner is idempotent.
    if not check_workspace(workspace, user, group):
        raise RuntimeError(
            "Workspace validation failed after creation"
        )

    subprocess.run(
        [
            "/usr/bin/python3",
            "/opt/plazapanel/provision_django_sockets.py",
            "--apply",
        ],
        check=True,
        timeout=120
    )

    socket_name = f"plazapanel-django-{user}.socket"

    subprocess.run(
        ["systemctl", "is-active", "--quiet", socket_name],
        check=True,
        timeout=15
    )

    print("SUCCESS: Django hosting enabled")
    print("Socket:", socket_name)


if __name__ == "__main__":
    try:
        main()
    except (
        RuntimeError,
        ValueError,
        OSError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
    ) as exc:
        print(
            f"ERROR: Django activation failed: {exc}",
            file=sys.stderr
        )
        sys.exit(1)
