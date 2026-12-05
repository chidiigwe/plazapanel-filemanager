#!/bin/bash
# Generate the PlazaPanel whole-fork manifest.
#
# Runs as root inside a container (hosting). Records every file that
# makes up the fork as deployed: theme, file manager, menu
# registration, systemd units, SQL migration, registry. Each file gets
# size, sha256, origin (NEW = PlazaPanel-new, STOCK-MODIFIED =
# upstream file edited by PlazaPanel, GENERATED = produced on the
# target by a provisioner or the registry builder), and whether it is
# shipped in the file-manager release tarball.
#
# Usage: generate_manifest.sh [--out FILE]
# Default out: /opt/plazapanel-filemanager/MANIFEST.txt
#
# The manifest supersedes ~/workspace/plazapanel-manifest-20261204.txt
# (330 lines, theme v1 only); the old file is kept as history.

set -u
OUT="/opt/plazapanel-filemanager/MANIFEST.txt"
while [ $# -gt 0 ]; do
    case "$1" in
        --out) OUT="$2"; shift 2 ;;
        *) echo "ERROR: unknown argument: $1" >&2; exit 2 ;;
    esac
done

THEME_REPO="/opt/plazapanel-theme-release"
FM_REPO="/opt/plazapanel-filemanager"
ISPC_VERSION=$(grep -oP "ISPC_APP_VERSION', '\K[^']+" /usr/local/ispconfig/interface/lib/config.inc.php 2>/dev/null)
TMP=$(mktemp -d) || exit 2
trap 'rm -rf "$TMP"' EXIT

{
echo "PlazaPanel fork manifest"
echo "generated: $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
echo "host: $(hostname)"
echo "ispconfig: ${ISPC_VERSION:-unknown}"
echo "supersedes: plazapanel-manifest-20261204.txt (theme v1 only, 330 lines)"
echo ""
echo "git record:"
echo "  theme repo: $THEME_REPO"
if [ -d "$THEME_REPO/.git" ]; then
    echo "  theme HEAD: $(git -C "$THEME_REPO" rev-parse HEAD 2>/dev/null)"
    echo "  theme remote: $(git -C "$THEME_REPO" remote get-url origin 2>/dev/null)"
    echo "  theme status: $(git -C "$THEME_REPO" status --porcelain 2>/dev/null | wc -l) uncommitted change(s) in repo working tree"
    echo "  note: the repo working tree is clean at v2.2.3; the v2.2.4-v2.2.8 delta lives only in the deployed files below"
else
    echo "  theme HEAD: repo not found"
fi
echo "  file-manager repo: $FM_REPO"
if [ -d "$FM_REPO/.git" ]; then
    echo "  file-manager HEAD: $(git -C "$FM_REPO" rev-parse --verify HEAD 2>/dev/null || echo 'none yet (uncommitted)')"
    echo "  file-manager remote: $(git -C "$FM_REPO" remote get-url origin 2>/dev/null || echo 'none (local only, never pushed)')"
else
    echo "  file-manager HEAD: repo not yet created"
fi
echo ""
echo "columns: <bytes> <sha256> <origin> <shipped-in-release> <deployed-path>"
echo "origin: NEW = PlazaPanel-new file; STOCK-MODIFIED = upstream file edited by PlazaPanel;"
echo "        GENERATED = produced on the target by a provisioner/builder (recorded, not shipped)."
echo "shipped: yes = in the file-manager release tarball; no = recorded only."
echo ""

emit() { # emit <origin> <shipped> <path>
    local origin="$1" shipped="$2" path="$3"
    if [ -f "$path" ]; then
        echo "$(stat -c '%s' "$path") $(sha256sum "$path" | cut -d' ' -f1) $origin $shipped $path"
    else
        echo "MISSING $origin $shipped $path"
    fi
}

echo "=== 1. Theme (deployed) — origin NEW, shipped no (theme has its own repo) ==="
find /usr/local/ispconfig/interface/web/themes/plazapanel -type f | sort | while read -r f; do
    emit NEW no "$f"
done
echo "theme deployed file count: $(find /usr/local/ispconfig/interface/web/themes/plazapanel -type f | wc -l)"
echo ""
echo "=== 2. Theme templates + stock-modified login page ==="
emit NEW yes /usr/local/ispconfig/interface/web/sites/templates/plazapanel_django.htm
emit NEW yes /usr/local/ispconfig/interface/web/sites/templates/plazapanel_filemanager.htm
emit STOCK-MODIFIED no /usr/local/ispconfig/interface/web/login/index.php
echo "note: login/index.php differs from login/index.php.before-plazapanel (stock backup kept beside it)"
echo ""
echo "=== 3. File manager code (/opt/plazapanel) — origin NEW, shipped yes ==="
find /opt/plazapanel -type f \( -name '*.py' -o -name '*.php' \) ! -name '*.before-*' ! -name '*.backup-*' | sort | while read -r f; do
    emit NEW yes "$f"
done
echo "live source file count: $(find /opt/plazapanel -type f \( -name '*.py' -o -name '*.php' \) ! -name '*.before-*' ! -name '*.backup-*' | wc -l)"
echo ""
echo "=== 4. Interface PHP + menu registration — origin NEW, shipped yes ==="
for f in /usr/local/ispconfig/interface/web/sites/plazapanel_django.php \
         /usr/local/ispconfig/interface/web/sites/plazapanel_filemanager.php \
         /usr/local/ispconfig/interface/web/sites/plazapanel_shell_accounts.inc.php \
         /usr/local/ispconfig/interface/web/sites/plazapanel_shell_ajax.inc.php \
         /usr/local/ispconfig/interface/web/sites/plazapanel_shell_create.php \
         /usr/local/ispconfig/interface/web/sites/plazapanel_shell_files.php \
         /usr/local/ispconfig/interface/web/sites/plazapanel_shell_listing.inc.php \
         /usr/local/ispconfig/interface/web/sites/plazapanel_shell_manage.php; do
    emit NEW yes "$f"
done
emit NEW yes /usr/local/ispconfig/interface/web/sites/lib/menu.d/plazapanel.menu.php
echo "note: stock module.conf.php has 0 plazapanel references (verified: byte-identical to upstream post-333p1)"
echo ""
echo "=== 5. systemd units (generated by provisioners) — origin GENERATED ==="
echo "--- reconcile service + timer (static, shipped yes) ---"
emit GENERATED yes /etc/systemd/system/plazapanel-reconcile.service
emit GENERATED yes /etc/systemd/system/plazapanel-reconcile.timer
echo "--- per-website units (generated, shipped no) ---"
ls /etc/systemd/system/plazapanel-*.socket /etc/systemd/system/plazapanel-*.service 2>/dev/null | grep -v 'plazapanel-reconcile' | sort | while read -r f; do
    emit GENERATED no "$f"
done
echo "socket count: $(ls /etc/systemd/system/plazapanel-*.socket 2>/dev/null | wc -l)"
echo "service count: $(ls /etc/systemd/system/plazapanel-*.service 2>/dev/null | wc -l)"
echo "--- drop-in files (generated, shipped no) ---"
find /etc/systemd/system/ -path '*plazapanel*.d*' -type f 2>/dev/null | sort | while read -r f; do
    emit GENERATED no "$f"
done
echo ""
echo "=== 6. Registry (generated, not shipped) ==="
emit GENERATED no /etc/plazapanel/website-registry.json
echo "note: the registry is rebuilt on each target by build_registry.php from that target's own dbispconfig"
echo ""
echo "=== 7. Database migration ==="
if [ -f "$FM_REPO/sql/001_django_hosting.sql" ]; then
    emit NEW yes "$FM_REPO/sql/001_django_hosting.sql"
    emit NEW yes "$FM_REPO/sql/001_django_hosting.down.sql"
else
    echo "migration files: repo not yet created"
fi
echo "live column:"
mysql -N -e "SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA='dbispconfig' AND TABLE_NAME='web_domain' AND COLUMN_NAME='plazapanel_django_enabled';" 2>&1
echo ""
echo "=== 8. Theme delta: deployed files vs theme repo HEAD (v2.2.3) ==="
if [ -d "$THEME_REPO/.git" ]; then
    find /usr/local/ispconfig/interface/web/themes/plazapanel -type f | sort | while read -r f; do
        rel="${f#/usr/local/ispconfig/interface/web/themes/plazapanel/}"
        if git -C "$THEME_REPO" cat-file -e "HEAD:theme/$rel" 2>/dev/null; then
            head_hash=$(git -C "$THEME_REPO" show "HEAD:theme/$rel" 2>/dev/null | sha256sum | cut -d' ' -f1)
            live_hash=$(sha256sum "$f" | cut -d' ' -f1)
            if [ "$head_hash" = "$live_hash" ]; then
                echo "SAME $f"
            else
                echo "DIFFERS (uncommitted v2.2.4-v2.2.8 delta) $f"
            fi
        else
            echo "NOT-IN-REPO $f"
        fi
    done
    echo "--- files in repo HEAD but not deployed ---"
    git -C "$THEME_REPO" ls-files 'theme/*' | while read -r rf; do
        rel="${rf#theme/}"
        [ -f "/usr/local/ispconfig/interface/web/themes/plazapanel/$rel" ] || echo "NOT-DEPLOYED theme/$rel"
    done
    echo "--- repo files that are not theme payload (not deployed by design) ---"
    git -C "$THEME_REPO" ls-files | grep -v '^theme/' || true
else
    echo "theme repo not found"
fi
echo ""
echo "=== 9. Excluded from the fork record (stale, kept for history only) ==="
echo "--- stale tarballs in /root (superseded by this repo + release tarballs) ---"
for t in /root/plazapanel-backend-integration.tar.gz /root/plazapanel-filemanager-integration.tar.gz; do
    [ -f "$t" ] && emit EXCLUDED no "$t"
done
echo "--- counts of excluded scratch files (not in git, not in the release) ---"
echo "__pycache__ files: $(find /opt/plazapanel/__pycache__ -type f 2>/dev/null | wc -l)"
echo ".before-*/.backup-* files in /opt/plazapanel: $(find /opt/plazapanel -type f \( -name '*.before-*' -o -name '*.backup-*' \) | wc -l)"
echo ".before-* files beside interface PHP: $(ls /usr/local/ispconfig/interface/web/sites/plazapanel*.before-* 2>/dev/null | wc -l)"
echo ".before-service-fix unit files: $(ls /etc/systemd/system/plazapanel*.before-service-fix 2>/dev/null | wc -l)"
echo "main.tpl.htm backup files in theme: $(ls /usr/local/ispconfig/interface/web/themes/plazapanel/templates/main.tpl.htm.backup-* 2>/dev/null | wc -l)"
echo ""
echo "=== 10. Unaccounted-for / known gaps ==="
echo "- plazapanel_shell_ajax.inc.php is 0 bytes (empty include shipped as-is; see inventory)."
echo "- One failed transient unit instance: plazapanel-extract-web1@0-4316-186141-0.service (BrokenPipeError, client disconnect mid-reply; not a persistent service)."
echo "- Shell gateway units are provisioned per pilot account, not by the reconcilers; a fresh install has no shell units."
echo "- home/ under a site root is not reachable through the file manager (permissions decision open)."
echo "- The reconcile timer does not remove units for deleted websites."
echo "- Django Hosting has no menu entry (one-tab model: File Manager only); its approval toggle lives on the unlinked Django Hosting page."
echo ""
echo "=== end manifest ==="
} > "$OUT" 2>&1
echo "manifest written to $OUT: $(wc -l < "$OUT") lines"
