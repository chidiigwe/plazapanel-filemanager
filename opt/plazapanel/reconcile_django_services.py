#!/usr/bin/env python3
"""Reconcile PlazaPanel Django File Manager services with website approval.

Preview by default.
Only --apply changes systemd service states.
Never removes website files or directories.
"""

import argparse
import os
import re
import subprocess
from pathlib import Path

from provision_file_sockets import load_registry, validate_site
from provision_django_sockets import check_workspace

SERVICE_TYPES = (
    "plazapanel-django-{user}",
    "plazapanel-django-upload-{user}",
    "plazapanel-django-extract-{user}",
)


def systemctl(*args):
    return subprocess.run(
        ["systemctl", *args],
        check=True,
        timeout=30,
    )


def unit_exists(unit):
    result = subprocess.run(
        ["systemctl", "show", unit, "--property=LoadState", "--value"],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    return result.stdout.strip() == "loaded"



def stop_connection_instances(user, apply):
    """Stop active upload/extraction instances for one website only."""
    result = subprocess.run(
        [
            "systemctl", "list-units",
            "--all", "--full", "--plain", "--no-legend",
            "--type=service",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )

    prefixes = (
        f"plazapanel-django-upload-{user}@",
        f"plazapanel-django-extract-{user}@",
    )

    for line in result.stdout.splitlines():
        fields = line.split()
        if not fields:
            continue

        unit = fields[0]

        if not (
            unit.endswith(".service")
            and any(unit.startswith(prefix) for prefix in prefixes)
        ):
            continue

        print(f"  STOP CONNECTION: {unit}")

        if apply:
            systemctl("stop", unit)


def reconcile_site(website_id, site, server_id, apply):
    user, group, web_root = validate_site(
        website_id, site, server_id
    )

    if not re.fullmatch(r"web[1-9][0-9]*", user):
        raise RuntimeError("Invalid website Unix identity")

    approved = site.get("django_enabled") is True
    workspace = Path(web_root) / "django"

    units = [
        pattern.format(user=user) + ".socket"
        for pattern in SERVICE_TYPES
    ]

    print(f"\nWebsite {website_id}: {site['domain']}")
    print(f"  Django approved: {approved}")
    print(f"  Workspace: {workspace}")

    if approved:
        if not check_workspace(workspace, user, group):
            print("  PENDING: Private Django workspace not provisioned")
            return

        if not all(unit_exists(unit) for unit in units):
            print("  PENDING: One or more Django socket units are missing")
            return

        for unit in units:
            print(f"  ENABLE: {unit}")
            if apply:
                systemctl("enable", "--now", unit)

    else:
        for unit in units:
            print(f"  REVOKE: {unit}")

            if apply and unit_exists(unit):
                systemctl("disable", "--now", unit)

        # Stop connection-specific Django workers for this website.
        stop_connection_instances(user, apply)

        # Stop persistent Django workers after disabling sockets.
        # Do not touch the separate public /web File Manager.
        if apply:
            service = f"plazapanel-django-{user}.service"
            if unit_exists(service):
                systemctl("stop", service)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply service changes; default is preview",
    )
    parser.add_argument(
        "--website-id",
        type=int,
        help="Reconcile only the specified website",
    )
    args = parser.parse_args()

    if os.geteuid() != 0:
        parser.error("Root privileges required")

    registry = load_registry()
    sites = registry["sites"]

    if len(sites) > 10000:
        raise RuntimeError("Website registry limit exceeded")

    print("PlazaPanel Django Service Reconciliation")
    print("Mode:", "APPLY" if args.apply else "PREVIEW")

    if args.website_id is not None:
        if args.website_id < 1:
            parser.error("Invalid website ID")

        key = str(args.website_id)

        if key not in sites:
            parser.error("Website is not in the trusted registry")

        selected_sites = [(key, sites[key])]
    else:
        selected_sites = sorted(
            sites.items(), key=lambda item: int(item[0])
        )

    for website_id, site in selected_sites:
        reconcile_site(
            website_id,
            site,
            registry["server_id"],
            args.apply,
        )

    print("\nComplete.")


if __name__ == "__main__":
    main()
