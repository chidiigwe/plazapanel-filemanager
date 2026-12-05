#!/usr/bin/env python3
"""One-request PlazaPanel Django ZIP extraction socket worker.

Executed by systemd as the website's Unix user.
The Django root is fixed in the root-owned systemd service.
"""

import json
import os
import re
import socket
import subprocess
import sys

from plazapanel_ipc_auth import reject, verify_peer

MAX_REQUEST = 4096
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")


def receive(sock):
    message = bytearray()

    while len(message) <= MAX_REQUEST:
        char = sock.recv(1)
        if not char:
            raise ValueError("Incomplete request")
        if char == b"\n":
            break
        message.extend(char)
    else:
        raise ValueError("Request too large")

    request = json.loads(message.decode("utf-8"))

    if not isinstance(request, dict):
        raise ValueError("Invalid request")

    if set(request) not in ({"archive", "destination"}, {"archive", "destination", "directory"}):
        raise ValueError("Unexpected request fields")

    archive = request["archive"]
    destination = request["destination"]

    if not isinstance(archive, str) or not NAME.fullmatch(archive):
        raise ValueError("Invalid archive filename")

    if not archive.lower().endswith(".zip"):
        raise ValueError("Only ZIP archives are supported")

    if (
        not isinstance(destination, str)
        or not NAME.fullmatch(destination)
        or destination.startswith(".")
    ):
        raise ValueError("Invalid destination")

    directory = request.get("directory", "")

    if not isinstance(directory, str) or len(directory) > 2048:
        raise ValueError("Invalid directory")

    return archive, destination, directory


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Expected configured Django workspace")

    if os.geteuid() == 0:
        raise SystemExit("Extraction must not run as root")

    root = sys.argv[1]

    sock = socket.socket(fileno=os.dup(0))
    sock.settimeout(900)

    if not verify_peer(sock):
        reject(sock)
        return

    try:
        try:
            archive, destination, directory = receive(sock)

            command = [
                "/usr/bin/python3",
                "-B",
                "/opt/plazapanel/site_extract_zip.py",
                "--root",
                root,
                "--directory",
                directory,
                "--archive",
                archive,
                "--destination",
                destination,
                "--apply",
            ]

            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=900,
                check=False,
            )

            if result.returncode == 0:
                response = {
                    "ok": True,
                    "destination": destination,
                    "message": "ZIP extracted successfully.",
                }
            else:
                print(
                    "PlazaPanel extraction rejected:",
                    result.stderr[-1500:],
                    file=sys.stderr,
                    flush=True,
                )
                if "Executable file type is not allowed" in result.stderr:
                    error = (
                        "Executable files cannot be extracted here. "
                        "Remove script files from the archive and "
                        "try again."
                    )
                else:
                    error = (
                        "Extraction rejected. Check that the "
                        "archive is valid and the destination "
                        "folder does not already exist."
                    )
                response = {
                    "ok": False,
                    "error": error,
                }

        except (
            ValueError,
            OSError,
            UnicodeError,
            subprocess.TimeoutExpired,
            json.JSONDecodeError,
        ) as exc:
            print(
                "PlazaPanel extraction error:",
                type(exc).__name__,
                file=sys.stderr,
                flush=True,
            )
            response = {
                "ok": False,
                "error": "Extraction failed or request was invalid.",
            }

        sock.sendall(
            (json.dumps(response) + "\n").encode("utf-8")
        )

    finally:
        sock.close()


if __name__ == "__main__":
    main()
