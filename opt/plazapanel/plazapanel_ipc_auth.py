#!/usr/bin/env python3
"""PlazaPanel IPC tenant authentication (blocker 1).

Every live Unix-socket worker must verify its peer with SO_PEERCRED
before reading any request. The only legitimate peer is the ISPConfig
interface PHP, which runs as user ``ispconfig`` (uid 1002, via
``SuexecUserGroup ispconfig ispconfig`` in the ISPConfig Apache vhost;
live php-cgi processes confirm this). Uid 0 (root) is allowed for admin
CLI use, matching the existing check in shell_gateway.py. Every other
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

import socket
import struct
import sys

# ispconfig (ISPConfig interface PHP) and root (admin CLI only).
ALLOWED_PEER_UIDS = frozenset({0, 1002})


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
