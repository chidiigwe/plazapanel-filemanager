#!/usr/bin/env python3
"""Activate PlazaPanel File Manager services for an authorized website.

Root-only administrative command. No direct web access.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

BASE = Path("/opt/plazapanel")


def run(*args):
    subprocess.run(args, check=True, timeout=120)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("domain", help="Exact ISPConfig website domain")
    args = parser.parse_args()

    if os.geteuid() != 0:
        parser.error("Root privileges required")

    import json
    from provision_file_sockets import load_registry, validate_site

    # Always use fresh ISPConfig data.
    run("/usr/bin/php", str(BASE / "build_registry.php"))

    registry = load_registry()
    matches = [
        (key, site)
        for key, site in registry["sites"].items()
        if site.get("domain", "").lower() == args.domain.lower()
    ]

    if len(matches) != 1:
        raise RuntimeError(
            "Website is not uniquely registered as active and valid. "
            "Check ISPConfig provisioning, ownership and registry logs."
        )

    key, site = matches[0]

    user, group, root = validate_site(
        key, site, registry["server_id"]
    )

    print(f"WEBSITE: {args.domain}", flush=True)
    print(f"ACCOUNT: {user}:{group}", flush=True)
    print(f"ROOT: {root}", flush=True)

    # Existing provisioners validate identities and create only missing units.
    for script in (
        "provision_file_sockets.py",
        "provision_standard_sites.py",
        "provision_web_extract_sockets.py",
    ):
        print(f"RUNNING: {script}", flush=True)
        run("/usr/bin/python3", str(BASE / script), "--apply")

    services = (
        f"plazapanel-file-{user}.socket",
        f"plazapanel-upload-{user}.socket",
        f"plazapanel-extract-{user}.socket",
    )

    for service in services:
        status = subprocess.run(
            ["systemctl", "is-active", "--quiet", service],
            check=False,
        )

        if status.returncode != 0:
            raise RuntimeError(f"Service inactive: {service}")

        print(f"ACTIVE: {service}")

    print(f"FILE MANAGER ACTIVATED: {args.domain}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ACTIVATION FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
