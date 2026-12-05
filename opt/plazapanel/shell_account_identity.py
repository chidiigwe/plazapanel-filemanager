#!/usr/bin/env python3
"""
Resolve an existing ISPConfig SSH/SFTP Unix account.

This module only verifies local account identity, home paths,
and the website root shared by the file-access surfaces.
ISPConfig PHP authorization must happen separately.

It does not create accounts, directories, or sockets.
"""

import os
import pwd
import re
import stat

USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]*[$]?$")
HOME_RE = re.compile(
    r"^/var/www/clients/client[0-9]+/"
    r"web[0-9]+/home/([a-z_][a-z0-9_-]*[$]?)$"
)

SITE_ROOT_RE = re.compile(
    r"^/var/www/clients/client[0-9]+/web[0-9]+$"
)


def resolve_home(username):
    if not isinstance(username, str):
        raise ValueError("Invalid username")

    if not USERNAME_RE.fullmatch(username):
        raise ValueError("Invalid username")

    account = pwd.getpwnam(username)
    home = account.pw_dir

    match = HOME_RE.fullmatch(home)

    if not match or match.group(1) != username:
        raise ValueError("Unexpected ISPConfig home directory")

    if os.path.normpath(home) != home:
        raise ValueError("Noncanonical home directory")

    current = "/"

    for part in home.strip("/").split("/"):
        current = os.path.join(current, part)
        info = os.lstat(current)

        if stat.S_ISLNK(info.st_mode):
            raise ValueError("Symbolic link in home path")

        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("Non-directory path component")

    info = os.stat(home, follow_symlinks=False)

    if info.st_uid != account.pw_uid:
        raise ValueError("Home ownership mismatch")

    return {
        "username": username,
        "uid": account.pw_uid,
        "gid": account.pw_gid,
        "home": home,
    }


def resolve_site_root(username):
    """Resolve the website root shared by every file-access surface.

    The SSH/SFTP account home is
    ``<site root>/home/<username>``; the site root is its
    grandparent. The root itself is ISPConfig root-owned, so
    identity is anchored on the web/ docroot, which must belong
    to the account's user on the same device -- the same rule
    the file workers apply. Nothing is created here.
    """
    account = resolve_home(username)

    site_root = os.path.dirname(
        os.path.dirname(account["home"])
    )

    if not SITE_ROOT_RE.fullmatch(site_root):
        raise ValueError("Unexpected ISPConfig site root")

    if os.path.normpath(site_root) != site_root:
        raise ValueError("Noncanonical site root")

    info = os.stat(site_root, follow_symlinks=False)

    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid not in (0, account["uid"])
    ):
        raise ValueError("Unexpected site root ownership")

    web_info = os.stat(
        os.path.join(site_root, "web"),
        follow_symlinks=False,
    )

    if (
        not stat.S_ISDIR(web_info.st_mode)
        or web_info.st_uid != account["uid"]
        or web_info.st_dev != info.st_dev
    ):
        raise ValueError("Website ownership mismatch")

    return dict(account, site_root=site_root)


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        sys.exit("Usage: shell_account_identity.py USERNAME")

    try:
        result = resolve_site_root(sys.argv[1])
        print("VALID ACCOUNT")
        print("Username:", result["username"])
        print("UID:", result["uid"])
        print("GID:", result["gid"])
        print("Home:", result["home"])
        print("Site root:", result["site_root"])
    except (KeyError, OSError, ValueError) as error:
        print("REJECTED:", error)
        sys.exit(1)
