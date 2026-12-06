#!/usr/bin/env python3
"""PlazaPanel website provisioning reconciliation.

Refreshes the ISPConfig website registry and provisions missing
website services, including the Django socket units for websites
whose django/ workspace exists. Also syncs Django socket states
with approval: approved websites get their Django sockets
enabled, revoked websites get them disabled (and their
connection workers stopped). Does not remove website files or
directories, and does not remove or disable non-Django services.
"""

import fcntl
import os
import subprocess
import sys
from pathlib import Path

LOCK = Path("/run/plazapanel-reconcile.lock")
BASE = Path("/opt/plazapanel")


def run(command):
    print("+", " ".join(command), flush=True)
    # Panel's systemd is slow (daemon-reload alone is ~25s); a
    # 23-site provision can legitimately take several minutes.
    subprocess.run(command, check=True, timeout=600)


def main():
    if os.geteuid() != 0:
        raise RuntimeError("Root execution required")

    with LOCK.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another reconciliation is running")
            return

        run(["/usr/bin/php", str(BASE / "build_registry.php")])

        for script in (
            "provision_file_sockets.py",
            "provision_standard_sites.py",
            "provision_web_extract_sockets.py",
            "provision_django_sockets.py",
            "provision_django_upload_sockets.py",
            "provision_django_extract_sockets.py",
            # Last: enable Django sockets for approved websites
            # and disable them for revoked ones. The Django
            # provisioners above only create missing units, for
            # websites whose django/ workspace already exists;
            # this step is what makes the File Manager Django
            # toggle take effect (within one timer cycle).
            "reconcile_django_services.py",
        ):
            run([
                "/usr/bin/python3",
                str(BASE / script),
                "--apply",
            ])

        print("PlazaPanel website reconciliation complete")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"PlazaPanel reconciliation failed: {exc}", file=sys.stderr)
        sys.exit(1)
