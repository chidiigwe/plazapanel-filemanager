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


def unit_state(unit):
    """Load/active/enabled state for one unit, or None when
    systemd cannot report it.

    One systemctl call per unit; callers use it to skip no-op
    enable/disable work, so a steady-state reconciliation does
    not turn into several expensive --now calls when systemd is
    slow (a deploy-time daemon-reload runs ~25s, and a slow
    --now once timed out a whole reconciliation).
    """
    result = subprocess.run(
        [
            "systemctl", "show", unit,
            "--property=LoadState,ActiveState,UnitFileState",
            "--value",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    values = result.stdout.strip().splitlines()
    if len(values) != 3:
        return None
    return {
        "loaded": values[0] == "loaded",
        "active": values[1] == "active",
        "enabled": values[2] == "enabled",
    }


def unit_exists(unit):
    state = unit_state(unit)
    return state is not None and state["loaded"]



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

        states = {unit: unit_state(unit) for unit in units}

        if not all(
            state is not None and state["loaded"]
            for state in states.values()
        ):
            print("  PENDING: One or more Django socket units are missing")
            return

        for unit in units:
            state = states[unit]
            if state["enabled"] and state["active"]:
                print(f"  ENABLED: {unit}")
            else:
                print(f"  ENABLE: {unit}")
                if apply:
                    systemctl("enable", "--now", unit)

    else:
        for unit in units:
            state = unit_state(unit)
            if state is not None and (
                state["enabled"] or state["active"]
            ):
                print(f"  REVOKE: {unit}")

                if apply:
                    systemctl("disable", "--now", unit)
            else:
                print(f"  REVOKED: {unit}")

        # Stop connection-specific Django workers for this website.
        stop_connection_instances(user, apply)

        # Stop persistent Django workers after disabling sockets.
        # Do not touch the separate public /web File Manager.
        if apply:
            service = f"plazapanel-django-{user}.service"
            state = unit_state(service)
            if state is not None and state["active"]:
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
