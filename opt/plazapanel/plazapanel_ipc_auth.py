#!/usr/bin/env python3
"""PlazaPanel IPC tenant authentication (blocker 1).

Every live Unix-socket worker must verify its peer with SO_PEERCRED
before reading any request. The only legitimate peer is the ISPConfig
interface PHP, which runs as user ``ispconfig`` (via
``SuexecUserGroup ispconfig ispconfig`` in the ISPConfig Apache vhost).
The ispconfig uid differs per target (1002 in hosting, 5003 in
panel), so it is resolved by name at import time, never hardcoded.
Uid 0 (root) is allowed for admin CLI use, matching the existing
check in shell_gateway.py. Every other
uid -- notably www-data (33, which is a member of group ispconfig and
could otherwise connect through the 0660 socket mode) and the website
users web1..web5 -- is rejected and the rejection is logged.

This is the tenant check: each worker already runs as User=webN with
its root fixed by the root-owned systemd unit, and every operation
resolves paths with fd-relative O_NOFOLLOW walks from that fixed root
(see site_rename.open_target_directory and the equivalent helpers in
site_edit, site_trash and site_download), so an authenticated peer can
still only touch its own site's tree.
"""

import pwd
import socket
import struct
import sys


def _allowed_peer_uids():
    """Root plus the ISPConfig interface user, resolved by name.

    The ispconfig uid differs per target, so it must be looked up,
    not hardcoded. Falls back to 1002 (hosting's uid) when the user
    cannot be resolved.
    """
    uids = {0}
    try:
        uids.add(pwd.getpwnam("ispconfig").pw_uid)
    except KeyError:
        uids.add(1002)
    return frozenset(uids)


# ispconfig (ISPConfig interface PHP) and root (admin CLI only).
ALLOWED_PEER_UIDS = _allowed_peer_uids()


def peer_credentials(conn):
    """Return (pid, uid, gid) of the peer, or None if unavailable."""
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        return struct.unpack("3i", raw)
    except (OSError, struct.error):
        return None


def verify_peer(conn):
    """True if the peer is an allowed IPC client, else False (logged)."""
    creds = peer_credentials(conn)
    if creds is None:
        print(
            "PlazaPanel IPC rejected peer: credentials unavailable",
            file=sys.stderr,
            flush=True,
        )
        return False
    pid, uid, gid = creds
    if uid not in ALLOWED_PEER_UIDS:
        print(
            "PlazaPanel IPC rejected peer: pid=%d uid=%d gid=%d"
            % (pid, uid, gid),
            file=sys.stderr,
            flush=True,
        )
        return False
    return True


def reject(conn):
    """Send a generic denial to an unauthenticated peer (best effort)."""
    try:
        conn.sendall(
            b'{"ok": false, "error": "Unauthorized IPC client"}\n'
        )
    except OSError:
        pass
