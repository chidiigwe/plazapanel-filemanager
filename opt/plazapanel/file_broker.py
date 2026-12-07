#!/usr/bin/env python3
"""
PlazaPanel 0.9.37
Registry-backed, read-only broker.

Root CLI testing only.
Not a socket service or web endpoint.
"""

import json
import os
import pwd
import grp
import re
import stat
import subprocess
import sys
from pathlib import Path

REGISTRY_DIR = "/etc/plazapanel"
REGISTRY = REGISTRY_DIR + "/website-registry.json"
WORKER = "/opt/plazapanel/file_worker.py"


def respond(data):
    print(json.dumps(data, ensure_ascii=True))


def fail(message):
    respond({"ok": False, "error": message})
    return 1


def load_registry():
    directory = os.stat(REGISTRY_DIR, follow_symlinks=False)

    if not stat.S_ISDIR(directory.st_mode):
        raise ValueError("Invalid registry directory")

    if directory.st_uid != 0 or directory.st_mode & 0o077:
        raise ValueError("Unsafe registry directory permissions")

    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(REGISTRY, flags)

    try:
        info = os.fstat(fd)

        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Invalid registry file")

        if info.st_uid != 0 or info.st_mode & 0o077:
            raise ValueError("Unsafe registry permissions")

        if info.st_size > 1024 * 1024:
            raise ValueError("Registry too large")

        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            fd = -1
            data = json.load(stream)

        if type(data) is not dict:
            raise ValueError("Invalid registry")

        if data.get("version") != 1:
            raise ValueError("Unsupported registry version")

        if type(data.get("server_id")) is not int:
            raise ValueError("Invalid server ID")

        sites = data.get("sites")
        if isinstance(sites, list) and not sites:
            # Legacy empty form: see provision_file_sockets.
            sites = data["sites"] = {}

        if not isinstance(sites, dict):
            raise ValueError("Invalid website registry")

        return data
    finally:
        if fd >= 0:
            os.close(fd)


def main():
    if os.geteuid() != 0:
        return fail("Administrative execution required.")

    if len(sys.argv) not in (2, 3):
        return fail("Usage: file_broker.py DOMAIN_ID [DIRECTORY]")

    try:
        domain_id = int(sys.argv[1])

        if domain_id < 1 or str(domain_id) != sys.argv[1]:
            raise ValueError()
    except ValueError:
        return fail("Invalid website identifier.")

    directory = sys.argv[2] if len(sys.argv) == 3 else ""

    try:
        registry = load_registry()
        site = registry["sites"].get(str(domain_id))

        if not isinstance(site, dict):
            return fail("Website is not registered.")

        if (
            site.get("domain_id") != domain_id
            or site.get("server_id") != registry["server_id"]
        ):
            return fail("Website mapping mismatch.")

        username = site.get("user")
        groupname = site.get("group")
        root = site.get("root")

        if not all(isinstance(x, str) for x in
                   (username, groupname, root)):
            return fail("Invalid website mapping.")

        if not re.fullmatch(r"web[0-9]+", username):
            return fail("Invalid website identity.")

        if not re.fullmatch(r"client[0-9]+", groupname):
            return fail("Invalid website group.")

        if not re.fullmatch(
            r"/var/www/clients/client[0-9]+/web[0-9]+",
            root
        ):
            return fail("Invalid website root.")

        account = pwd.getpwnam(username)
        group = grp.getgrnam(groupname)
        root_info = os.stat(root, follow_symlinks=False)

        # Site root is ISPConfig-owned (root); anchor on web/.
        web_info = os.stat(
            os.path.join(root, "web"), follow_symlinks=False
        )

        if (
            not stat.S_ISDIR(root_info.st_mode)
            or root_info.st_uid != 0
            or not stat.S_ISDIR(web_info.st_mode)
            or web_info.st_uid != account.pw_uid
            or web_info.st_gid != group.gr_gid
            or account.pw_uid == 0
            or group.gr_gid == 0
        ):
            return fail("Website ownership mismatch.")

        def drop_privileges():
            os.setgroups([])
            os.setgid(group.gr_gid)
            os.setuid(account.pw_uid)

        result = subprocess.run(
            ["/usr/bin/python3", WORKER, root, directory],
            preexec_fn=drop_privileges,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=10,
            check=False,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
        )

        if len(result.stdout) > 1024 * 1024:
            return fail("Worker response too large.")

        response = json.loads(result.stdout)

        if not isinstance(response, dict):
            return fail("Invalid worker response.")

        respond(response)
        return 0 if response.get("ok") is True else 1

    except (
        OSError, ValueError, KeyError,
        json.JSONDecodeError, subprocess.TimeoutExpired
    ):
        return fail("Broker operation denied or failed.")


if __name__ == "__main__":
    sys.exit(main())
