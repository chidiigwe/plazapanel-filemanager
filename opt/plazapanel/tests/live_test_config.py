"""Shared paths and socket helpers for the PlazaPanel live tests.

The live tests run inside the hosting container against the web2 test
site (testhosting.websiteplaza.net) only. No production site is ever
touched. All files the tests create live under the ``plazapanel-live-tests``
scratch directories and are removed by the suites that created them.
"""

import hashlib
import json
import socket

SITE_ROOT = "/var/www/clients/client1/web2"
WEB_ROOT = SITE_ROOT + "/web"
DJANGO_ROOT = SITE_ROOT + "/django"
PILOT_HOME = SITE_ROOT + "/home/chidiigwetestingssh"

SCRATCH = "plazapanel-live-tests"
WEB_SCRATCH = WEB_ROOT + "/" + SCRATCH
DJANGO_SCRATCH = DJANGO_ROOT + "/" + SCRATCH
PILOT_WORKSPACE = "plazapanel-pilot-949bd70e20"

FILE_SOCKET = "/run/plazapanel-file-web2.sock"
DJANGO_SOCKET = "/run/plazapanel-django-web2.sock"
UPLOAD_SOCKET = "/run/plazapanel-upload-web2.sock"
DJANGO_UPLOAD_SOCKET = "/run/plazapanel-django-upload-web2.sock"
EXTRACT_SOCKET = "/run/plazapanel-extract-web2.sock"
DJANGO_EXTRACT_SOCKET = "/run/plazapanel-django-extract-web2.sock"
ROOT_UPLOAD_SOCKET = "/run/plazapanel-root-upload-web2.sock"
ROOT_EXTRACT_SOCKET = "/run/plazapanel-root-extract-web2.sock"
SHELL_GATEWAY_SOCKET = "/run/plazapanel-shell-gateway.sock"
SHELL_LIST_SOCKET = "/run/plazapanel-shell-list-2.sock"
SHELL_SOCKET = "/run/plazapanel-shell-2.sock"
SHELL_CREATE_SOCKET = "/run/plazapanel-shell-create-2.sock"

UID_ISPCONFIG = 1002
UID_WWW_DATA = 33
UID_WEB2 = 1004

# Names of every test artefact start with this prefix so teardown
# can sweep up anything a failed test left behind without touching
# pre-existing files (such as the October upload-test files).
PREFIX = "lt-"


def recv_line(sock, limit=1024 * 1024):
    """Read one newline-terminated reply from a socket."""
    data = bytearray()
    while True:
        chunk = sock.recv(1)
        if not chunk:
            raise ValueError("Connection closed before reply")
        if chunk == b"\n":
            break
        data.extend(chunk)
        if len(data) > limit:
            raise ValueError("Reply too large")
    return bytes(data)


def socket_request(path, payload, timeout=15):
    """Send one JSON request to a live Unix socket, return the reply.

    A worker that rejects the peer (IPC authentication) closes the
    connection without reading the request, so the send can fail
    with BrokenPipeError after the worker has already sent its
    denial; the denial is still readable afterwards.
    """
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(path)
        try:
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        except BrokenPipeError:
            pass
        return json.loads(recv_line(sock).decode("utf-8"))
    finally:
        sock.close()


def socket_upload(path, directory, filename, data, timeout=60):
    """Send one upload (header + bytes) to a live upload socket."""
    header = {
        "directory": directory,
        "filename": filename,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(path)
        try:
            sock.sendall((json.dumps(header) + "\n").encode("utf-8"))
            sock.sendall(data)
        except BrokenPipeError:
            pass
        return json.loads(recv_line(sock).decode("utf-8"))
    finally:
        sock.close()
