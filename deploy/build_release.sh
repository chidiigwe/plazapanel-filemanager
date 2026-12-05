#!/bin/bash
# Build a PlazaPanel file-manager release tarball from this repo.
#
# Usage: build_release.sh [--repo DIR] [--out DIR] [--name NAME]
# Defaults: repo = the repo this script lives in, out = /root,
# name = plazapanel-YYYYMMDD-HHMMSS.
#
# The tarball contains exactly the files tracked by git plus the
# generated MANIFEST.txt, laid out on filesystem-root-relative paths
# (opt/..., usr/..., etc/...), plus MANIFEST-release.sha256, the
# sha256 list the deploy script verifies before installing anything.
# The theme is NOT in this tarball: it lives in its own repo.

set -u
REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="/root"
NAME="plazapanel-$(date +%Y%m%d-%H%M%S)"

while [ $# -gt 0 ]; do
    case "$1" in
        --repo) REPO="$2"; shift 2 ;;
        --out)  OUT="$2"; shift 2 ;;
        --name) NAME="$2"; shift 2 ;;
        *) echo "ERROR: unknown argument: $1" >&2; exit 2 ;;
    esac
done

[ -d "$REPO/.git" ] || { echo "ERROR: not a git repo: $REPO" >&2; exit 2; }
[ -f "$REPO/MANIFEST.txt" ] || { echo "ERROR: MANIFEST.txt missing in $REPO (run tools/generate_manifest.sh first)" >&2; exit 2; }
mkdir -p "$OUT" || { echo "ERROR: cannot create $OUT" >&2; exit 2; }

STAGE=$(mktemp -d) || { echo "ERROR: mktemp failed" >&2; exit 2; }
trap 'rm -rf "$STAGE"' EXIT

# Files shipped in the release: everything tracked by git except the
# generated-unit snapshot and the docs (record only, never installed).
cd "$REPO" || exit 2
git ls-files | grep -v '^systemd/generated/' | grep -v '^MANIFEST.txt' > "$STAGE/files.txt"
# MANIFEST.txt is shipped at the tarball root as the whole-fork record.
echo "MANIFEST.txt" >> "$STAGE/files.txt"

# Release-verification list: sha256 of every shipped file, paths
# relative to the tarball root, excluding MANIFEST.txt itself (it
# records the whole fork, not just the release).
> "$STAGE/MANIFEST-release.sha256"
while read -r f; do
    [ "$f" = "MANIFEST.txt" ] && continue
    sha256sum "$f" >> "$STAGE/MANIFEST-release.sha256"
done < "$STAGE/files.txt"

mkdir -p "$STAGE/root"
while read -r f; do
    mkdir -p "$STAGE/root/$(dirname "$f")"
    cp -a "$REPO/$f" "$STAGE/root/$f"
done < "$STAGE/files.txt"
cp -a "$STAGE/MANIFEST-release.sha256" "$STAGE/root/MANIFEST-release.sha256"
# Normalise modes: the staging tree must be readable by every user,
# because the deploy verification runs the verify client as the
# ispconfig and www-data users. (A copied file once arrived with
# mode 771 and an unmapped group, which made runuser reads fail.)
chmod -R a+rX "$STAGE/root"

TARBALL="$OUT/$NAME.tar.gz"
tar czf "$TARBALL" -C "$STAGE/root" . || { echo "ERROR: tar failed" >&2; exit 2; }

echo "release: $TARBALL"
echo "files: $(wc -l < "$STAGE/files.txt") + MANIFEST-release.sha256"
echo "size: $(stat -c %s "$TARBALL") bytes"
echo "sha256: $(sha256sum "$TARBALL" | cut -d' ' -f1)"
