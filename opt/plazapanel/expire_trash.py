#!/usr/bin/env python3
"""PlazaPanel trash expiry: purge trash items older than
TRASH_EXPIRY_DAYS (30 days), per website.

Two modes:

* Driver mode (no --root, run as root): iterate the website
  registry and run worker mode once per site as that site's
  Unix user, because trash directories are 0700 and owned by
  the website user. Runs daily from plazapanel-trash-expiry.timer.
* Worker mode (--root DIR, run as the website user): purge
  expired items for one site root (or Django workspace) only.
  Refuses any root outside the ISPConfig site pattern, and
  refuses to run as root -- the trash directory itself
  enforces ownership too (site_trash.open_trash requires the
  trash owner to match the effective uid).

Exit code is non-zero when any site fails. Nothing newer than
the threshold is ever purged; see site_trash.expire_trash.
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, "/opt/plazapanel")

from site_trash import TRASH_EXPIRY_DAYS, expire_trash  # noqa: E402

ROOT_PATTERN = re.compile(
    r"^/var/www/clients/client[0-9]+/web[0-9]+(/django)?$"
)


def worker(root):
    if os.geteuid() == 0:
        raise RuntimeError(
            "Worker mode must run as the website user, not root"
        )
    if not ROOT_PATTERN.fullmatch(root):
        raise RuntimeError(f"Refusing non-website root: {root}")
    real = os.path.realpath(root)
    if real != root or not os.path.isdir(real):
        raise RuntimeError(f"Invalid website root: {root}")
    result = expire_trash(root)
    print(
        f"{root}: examined={result['examined']} "
        f"expired={result['expired']} "
        f"skipped={result['skipped']} "
        f"purged={result['purged_count']} "
        f"failed={result['failed_count']}"
    )
    if result["failed"]:
        for failure in result["failed"]:
            print(f"  FAILED: {failure['name']}: {failure['reason']}")
    return 0 if result["failed_count"] == 0 else 1


def driver():
    if os.geteuid() != 0:
        raise RuntimeError("Driver mode requires root")

    # Imported here, not at module level: provision_file_sockets
    # is root-only (mode 700), and worker mode runs as the
    # website user, which must be able to import this module.
    from provision_file_sockets import load_registry

    registry = load_registry()
    sites = registry["sites"]

    print(
        "PlazaPanel trash expiry "
        f"(older than {TRASH_EXPIRY_DAYS} days)"
    )

    failures = 0
    for key in sorted(sites, key=int):
        site = sites[key]
        user = site["user"]
        root = site["root"]
        if not ROOT_PATTERN.fullmatch(root):
            print(f"SKIP {key} {site['domain']}: invalid root {root}")
            failures += 1
            continue
        # The site-root trash and the Django workspace trash
        # (<root>/django/.plazapanel-trash) are separate
        # directories; expire both when the workspace exists.
        roots = [root]
        django_root = root + "/django"
        if os.path.isdir(django_root):
            roots.append(django_root)
        for trash_root in roots:
            result = subprocess.run(
                [
                    "runuser", "-u", user, "--",
                    "/usr/bin/python3", "-B",
                    os.path.abspath(__file__),
                    "--root", trash_root,
                ],
                capture_output=True,
                text=True,
                timeout=300,
            )
            output = (result.stdout + result.stderr).strip()
            print(f"[{site['domain']}:{trash_root}] "
                  f"rc={result.returncode} {output}")
            if result.returncode != 0:
                failures += 1

    print(
        "Trash expiry complete: "
        f"{len(sites) - failures}/{len(sites)} sites clean"
    )
    return 0 if failures == 0 else 1


def main():
    parser = argparse.ArgumentParser(
        description="Purge PlazaPanel trash older than "
        f"{TRASH_EXPIRY_DAYS} days"
    )
    parser.add_argument(
        "--root",
        help="Worker mode: expire trash for one site root only",
    )
    args = parser.parse_args()

    try:
        if args.root is not None:
            return worker(args.root)
        return driver()
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"ERROR: trash expiry failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
