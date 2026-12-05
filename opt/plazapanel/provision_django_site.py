#!/usr/bin/env python3
"""Provision an isolated Django workspace for an ISPConfig website.

Administrative CLI only. Not directly callable by customers.
"""

import argparse
import os
import pwd
import stat

FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def open_path(path):
    """Open a directory without following symbolic links."""
    fd = os.open("/", FLAGS)

    try:
        for component in path.strip("/").split("/"):
            if not component or component in (".", ".."):
                raise ValueError("Invalid directory component")

            next_fd = os.open(component, FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd

        return fd
    except BaseException:
        os.close(fd)
        raise


def provision(client_id, website_id, dry_run):
    username = f"web{website_id}"
    account = pwd.getpwnam(username)

    root = (
        f"/var/www/clients/client{client_id}/"
        f"web{website_id}"
    )

    root_fd = open_path(root)

    try:
        root_info = os.fstat(root_fd)

        if root_info.st_uid != 0:
            raise ValueError("ISPConfig website root is not root-owned")

        web_fd = os.open("web", FLAGS, dir_fd=root_fd)

        try:
            web_info = os.fstat(web_fd)

            if web_info.st_uid != account.pw_uid:
                raise ValueError("Website owner does not match Unix account")

            if web_info.st_gid != account.pw_gid:
                raise ValueError("Website group does not match Unix account")

            if web_info.st_dev != root_info.st_dev:
                raise ValueError("Unexpected website filesystem")
        finally:
            os.close(web_fd)

        print(f"Website: {root}")
        print(f"Unix user: {username}")
        print(f"UID/GID: {account.pw_uid}/{account.pw_gid}")
        print(f"Django workspace: {root}/django")

        try:
            django_fd = os.open("django", FLAGS, dir_fd=root_fd)
        except FileNotFoundError:
            if dry_run:
                print("DRY RUN: would create Django workspace")
                return

            os.mkdir("django", 0o700, dir_fd=root_fd)
            django_fd = os.open("django", FLAGS, dir_fd=root_fd)

            try:
                os.fchown(
                    django_fd,
                    account.pw_uid,
                    account.pw_gid
                )
                os.fchmod(django_fd, 0o750)
            finally:
                os.close(django_fd)

            print("CREATED: Django workspace")
            return

        try:
            info = os.fstat(django_fd)

            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("Django workspace is not a directory")

            if (
                info.st_uid != account.pw_uid
                or info.st_gid != account.pw_gid
            ):
                raise ValueError(
                    "Existing Django directory has unexpected ownership"
                )

            if info.st_mode & 0o022:
                raise ValueError(
                    "Existing Django directory has unsafe write permissions"
                )

            print("EXISTS: Django workspace is correctly owned")
        finally:
            os.close(django_fd)

    finally:
        os.close(root_fd)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--client-id", type=int, required=True)
    parser.add_argument("--website-id", type=int, required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if os.geteuid() != 0:
        parser.error("Administrative provisioning requires root")

    if not (1 <= args.client_id <= 10000000):
        parser.error("Invalid client ID")

    if not (1 <= args.website_id <= 10000000):
        parser.error("Invalid website ID")

    provision(
        args.client_id,
        args.website_id,
        args.dry_run
    )


if __name__ == "__main__":
    main()
