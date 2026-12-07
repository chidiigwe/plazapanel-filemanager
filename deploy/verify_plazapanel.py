#!/usr/bin/env python3
"""PlazaPanel deploy verification client.

Run as root inside the target container; individual checks run as the
named Unix user through runuser so socket permissions are exercised
exactly as the ISPConfig PHP worker (uid 1002, user ispconfig) and an
unprivileged web user (www-data) would exercise them.

Subcommands (each exits 0 on PASS, 1 on FAIL, and prints one line):
  list           --socket PATH --directory DIR
                 List a site directory as the ispconfig user.
  upload-refused --socket PATH --directory DIR --filename NAME
                 Upload NAME as the ispconfig user; expect refusal.
  connect-denied --socket PATH
                 Connect as www-data; expect the connection to fail
                 or the request to be refused.
  sockets        Check every plazapanel-*.socket unit is active.
  login          Check the ISPConfig login page answers 200.
  sites          Check every registry site answers 200/301/302.
  menu           Check the menu.d fragment exists and parses.
"""

import argparse
import hashlib
import json
import socket
import subprocess
import time
import sys
from pathlib import Path

REGISTRY = Path("/etc/plazapanel/website-registry.json")


def recv_line(sock):
    data = bytearray()
    while True:
        chunk = sock.recv(1)
        if not chunk:
            raise ValueError("Connection closed before reply")
        if chunk == b"\n":
            break
        data.extend(chunk)
        if len(data) > 1024 * 1024:
            raise ValueError("Reply too large")
    return bytes(data)


def connect(path):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(15)
    sock.connect(path)
    return sock


def cmd_list(args):
    sock = connect(args.socket)
    try:
        sock.sendall((json.dumps({
            "operation": "list",
            "directory": args.directory,
            "page": 1,
            "per_page": 25,
        }) + "\n").encode("utf-8"))
        reply = json.loads(recv_line(sock).decode("utf-8"))
    finally:
        sock.close()
    if reply.get("ok") is True:
        entries = reply.get("entries", reply.get("items", []))
        print(f"PASS list {args.socket} directory={args.directory} "
              f"entries={len(entries)}")
        return 0
    print(f"FAIL list {args.socket}: {reply}")
    return 1


def cmd_upload_refused(args):
    payload = b"<?php echo 'plazapanel-verify'; ?>\n"
    header = {
        "directory": args.directory,
        "filename": args.filename,
        "size": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    sock = connect(args.socket)
    try:
        sock.sendall((json.dumps(header) + "\n").encode("utf-8"))
        sock.sendall(payload)
        reply = json.loads(recv_line(sock).decode("utf-8"))
    finally:
        sock.close()
    if reply.get("ok") is False:
        print(f"PASS upload-refused {args.socket} "
              f"filename={args.filename} error={reply.get('error')}")
        return 0
    print(f"FAIL upload-refused {args.socket}: upload was accepted: {reply}")
    return 1


def cmd_connect_denied(args):
    try:
        sock = connect(args.socket)
    except OSError as exc:
        print(f"PASS connect-denied {args.socket}: "
              f"connection failed as expected ({exc})")
        return 0
    try:
        sock.sendall((json.dumps({
            "operation": "list",
            "directory": "web",
            "page": 1,
            "per_page": 25,
        }) + "\n").encode("utf-8"))
        reply = json.loads(recv_line(sock).decode("utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"PASS connect-denied {args.socket}: "
              f"request failed as expected ({exc})")
        return 0
    finally:
        sock.close()
    if reply.get("ok") is False:
        print(f"PASS connect-denied {args.socket}: request refused")
        return 0
    print(f"FAIL connect-denied {args.socket}: "
          f"unprivileged user could list: {reply}")
    return 1


def run(argv):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    return result.returncode, (result.stdout + result.stderr).strip()


def cmd_sockets(_args):
    # Enumerate the unit files on disk: `systemctl list-unit-files`
    # asks systemd to enumerate every unit file, and on panel that
    # D-Bus call times out (~25s) and the check fails. The files on
    # disk are the same list, with no daemon round trip.
    sockets = sorted(
        p.name for p in Path("/etc/systemd/system").glob("plazapanel-*.socket")
    )
    if not sockets:
        print("FAIL sockets: no plazapanel socket units found")
        return 1
    # Only enabled units must be active. A socket can be correctly
    # disabled: the Django reconciler revokes the Django sockets of
    # websites without Django approval, and those stay inactive.
    failed = []
    enabled = 0
    disabled = 0
    for unit in sockets:
        rc, _ = run(["systemctl", "is-enabled", "--quiet", unit])
        if rc != 0:
            disabled += 1
            continue
        enabled += 1
        rc, out = run(["systemctl", "is-active", "--quiet", unit])
        if rc != 0:
            failed.append(unit)
    if failed:
        print(f"FAIL sockets: enabled but inactive: {', '.join(failed)}")
        return 1
    print(f"PASS sockets: {enabled} enabled plazapanel socket units active "
          f"({disabled} correctly disabled)")
    return 0


def cmd_login(_args):
    # Apache is reloaded just before verification, and on panel the
    # reload takes a while: the first probe can land mid-reload, so
    # retry a few times before failing.
    for _attempt in range(3):
        for url in ("https://localhost:8080/login/",
                    "https://localhost:8080/login/index.php"):
            rc, out = run(["curl", "-sk", "-o", "/dev/null", "-w", "%{http_code}",
                           "--max-time", "15", url])
            if out.strip() == "200":
                print(f"PASS login: {url} -> 200")
                return 0
        time.sleep(5)
    print("FAIL login: ISPConfig login page did not answer 200")
    return 1


def cmd_sites(_args):
    try:
        registry = json.loads(REGISTRY.read_text())
    except (OSError, ValueError) as exc:
        print(f"FAIL sites: cannot read registry: {exc}")
        return 1
    failed = []
    checked = 0
    # Sites are checked over plain HTTP on port 80. Port 443 on this
    # host speaks plain HTTP as well (a TLS handshake fails there
    # with "wrong version number"); HTTPS terminates at the
    # Cloudflare proxy in front of the host, so :443 is not a
    # serving check from inside the container.
    sites = registry.get("sites", {})
    if isinstance(sites, list) and not sites:
        # Legacy empty form: see provision_file_sockets.
        sites = {}

    for site in sites.values():
        domain = site.get("domain")
        if not domain:
            continue
        checked += 1
        rc, code = run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                        "--max-time", "20", "--resolve",
                        f"{domain}:80:127.0.0.1", f"http://{domain}/"])
        if code.strip() not in ("200", "301", "302", "303"):
            failed.append(f"{domain}={code.strip() or 'no-answer'}")
    if failed:
        print(f"FAIL sites: not serving: {', '.join(failed)}")
        return 1
    print(f"PASS sites: {checked} registry sites serving (200/301/302)")
    return 0


def cmd_menu(_args):
    fragment = Path("/usr/local/ispconfig/interface/web/sites/lib/menu.d/"
                    "plazapanel.menu.php")
    if not fragment.is_file():
        print("FAIL menu: menu.d fragment missing")
        return 1
    rc, out = run(["php", "-l", str(fragment)])
    if rc != 0:
        print(f"FAIL menu: fragment does not parse: {out}")
        return 1
    print("PASS menu: menu.d fragment present and parses")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("list")
    p.add_argument("--socket", required=True)
    p.add_argument("--directory", default="web")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("upload-refused")
    p.add_argument("--socket", required=True)
    p.add_argument("--directory", default="web")
    p.add_argument("--filename", default="pp-b5-verify.php")
    p.set_defaults(func=cmd_upload_refused)

    p = sub.add_parser("connect-denied")
    p.add_argument("--socket", required=True)
    p.set_defaults(func=cmd_connect_denied)

    p = sub.add_parser("sockets")
    p.set_defaults(func=cmd_sockets)

    p = sub.add_parser("login")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("sites")
    p.set_defaults(func=cmd_sites)

    p = sub.add_parser("menu")
    p.set_defaults(func=cmd_menu)

    args = parser.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
