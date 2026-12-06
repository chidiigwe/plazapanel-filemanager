#!/bin/bash
# PlazaPanel in-target installer.
#
# Runs as root INSIDE the target container. Invoked by
# plazapanel-deploy.sh (host side) after the release tarball has been
# extracted to a staging directory in the container. Never run by hand
# against a live container outside a deploy: it restarts services.
#
# Usage: install_in_target.sh --staging DIR --timestamp TS --release NAME
#
# Steps: back up current PlazaPanel files, dump dbispconfig, verify the
# staged release against its manifest, install files, run the DB
# migration idempotently, rebuild the registry, provision systemd
# units, restart only affected services, verify end to end.
# Every step is idempotent: re-running with the same release is safe.

set -u

STAGING=""
TIMESTAMP=""
RELEASE=""

while [ $# -gt 0 ]; do
    case "$1" in
        --staging)   STAGING="$2"; shift 2 ;;
        --timestamp) TIMESTAMP="$2"; shift 2 ;;
        --release)   RELEASE="$2"; shift 2 ;;
        *) echo "ERROR: unknown argument: $1" >&2; exit 2 ;;
    esac
done

[ -n "$STAGING" ] && [ -n "$TIMESTAMP" ] && [ -n "$RELEASE" ] || {
    echo "ERROR: --staging, --timestamp and --release are required" >&2
    exit 2
}
[ -d "$STAGING" ] || { echo "ERROR: staging dir missing: $STAGING" >&2; exit 2; }

BACKUP_DIR="/root/plazapanel-deploy-backups/$TIMESTAMP"
LOG_PREFIX="install[$TIMESTAMP]"
fail() { echo "ERROR: $LOG_PREFIX: $*" >&2; exit 1; }
note() { echo "INFO: $LOG_PREFIX: $*"; }

note "release=$RELEASE staging=$STAGING"

# ---------------------------------------------------------------- backup
note "backing up current PlazaPanel state to $BACKUP_DIR"
mkdir -p "$BACKUP_DIR" || fail "cannot create backup dir"
# On a first install none of this state exists yet: every copy below
# must tolerate a missing source (an unmatched glob makes cp fail),
# so the block as a whole always succeeds and only copies what is there.
{
    cp -a /opt/plazapanel "$BACKUP_DIR/opt-plazapanel" 2>/dev/null || true
    mkdir -p "$BACKUP_DIR/interface-web-sites"
    cp -a /usr/local/ispconfig/interface/web/sites/plazapanel_*.php \
          "$BACKUP_DIR/interface-web-sites/" 2>/dev/null || true
    mkdir -p "$BACKUP_DIR/menu.d"
    cp -a /usr/local/ispconfig/interface/web/sites/lib/menu.d/plazapanel.menu.php \
          "$BACKUP_DIR/menu.d/" 2>/dev/null || true
    mkdir -p "$BACKUP_DIR/templates"
    cp -a /usr/local/ispconfig/interface/web/sites/templates/plazapanel_*.htm \
          "$BACKUP_DIR/templates/" 2>/dev/null || true
    cp -a /etc/plazapanel "$BACKUP_DIR/etc-plazapanel" 2>/dev/null || true
    mkdir -p "$BACKUP_DIR/systemd"
    cp -a /etc/systemd/system/plazapanel-reconcile.service \
          /etc/systemd/system/plazapanel-reconcile.timer \
          /etc/systemd/system/plazapanel-trash-expiry.service \
          /etc/systemd/system/plazapanel-trash-expiry.timer \
          "$BACKUP_DIR/systemd/" 2>/dev/null || true
    cp -a /etc/systemd/system/plazapanel-*.socket \
          /etc/systemd/system/plazapanel-*.service \
          "$BACKUP_DIR/systemd/" 2>/dev/null || true
    true
} || fail "backup copy failed"
note "backup complete: $(find "$BACKUP_DIR" -type f | wc -l) files"

# ------------------------------------------------------------- db dump
note "dumping dbispconfig"
mysqldump --single-transaction --routines dbispconfig \
    > "$BACKUP_DIR/dbispconfig.sql" 2>"$BACKUP_DIR/mysqldump.err" \
    || fail "mysqldump failed: $(cat "$BACKUP_DIR/mysqldump.err")"
note "db dump complete: $(stat -c %s "$BACKUP_DIR/dbispconfig.sql") bytes"

# ------------------------------------------------------- verify release
note "verifying staged release against its manifest"
[ -f "$STAGING/MANIFEST-release.sha256" ] \
    || fail "staged release has no MANIFEST-release.sha256"
# Make the staging tree readable by every user: the verification
# step runs the verify client as the ispconfig and www-data users.
chmod -R a+rX "$STAGING" || fail "cannot fix staging modes"
(cd "$STAGING" && sha256sum -c MANIFEST-release.sha256) \
    || fail "staged release failed manifest verification"
note "release manifest verified"

# ------------------------------------------------------------- install
note "installing files from staging"
mkdir -p /opt/plazapanel || fail "cannot create /opt/plazapanel"
cp -a "$STAGING/opt/plazapanel/." /opt/plazapanel/ \
    || fail "install of /opt/plazapanel failed"
mkdir -p /usr/local/ispconfig/interface/web/sites/lib/menu.d \
         /usr/local/ispconfig/interface/web/sites/templates
cp -a "$STAGING/usr/local/ispconfig/interface/web/sites/plazapanel_filemanager.php" \
      /usr/local/ispconfig/interface/web/sites/ \
    || fail "install of interface PHP failed"
# The Django Hosting and Shell Browser pages were removed in
# the Dec 6, 2026 cleanup (the Django toggle lives in the File
# Manager now). Remove them from the target so a deploy does
# not leave orphaned pages behind; the backup above already
# holds copies.
rm -f /usr/local/ispconfig/interface/web/sites/plazapanel_django.php \
      /usr/local/ispconfig/interface/web/sites/plazapanel_shell_files.php \
      /usr/local/ispconfig/interface/web/sites/plazapanel_shell_accounts.inc.php \
      /usr/local/ispconfig/interface/web/sites/plazapanel_shell_ajax.inc.php \
      /usr/local/ispconfig/interface/web/sites/plazapanel_shell_create.php \
      /usr/local/ispconfig/interface/web/sites/plazapanel_shell_listing.inc.php \
      /usr/local/ispconfig/interface/web/sites/plazapanel_shell_manage.php \
      /usr/local/ispconfig/interface/web/sites/templates/plazapanel_django.htm
cp -a "$STAGING/usr/local/ispconfig/interface/web/sites/templates/plazapanel_filemanager.htm" \
      /usr/local/ispconfig/interface/web/sites/templates/ \
    || fail "install of templates failed"
cp -a "$STAGING/usr/local/ispconfig/interface/web/sites/lib/menu.d/plazapanel.menu.php" \
      /usr/local/ispconfig/interface/web/sites/lib/menu.d/ \
    || fail "install of menu.d fragment failed"
cp -a "$STAGING/etc/systemd/system/plazapanel-reconcile.service" \
      "$STAGING/etc/systemd/system/plazapanel-reconcile.timer" \
      "$STAGING/etc/systemd/system/plazapanel-trash-expiry.service" \
      "$STAGING/etc/systemd/system/plazapanel-trash-expiry.timer" \
      /etc/systemd/system/ \
    || fail "install of reconcile/trash-expiry units failed"

chown -R root:root /opt/plazapanel
# Provision scripts are root-only executables live (mode 700); git
# normalises that to 755, so restore the live mode here.
chmod 700 /opt/plazapanel/enable_django_site.py \
          /opt/plazapanel/provision_django_extract_sockets.py \
          /opt/plazapanel/provision_django_site.py \
          /opt/plazapanel/provision_django_sockets.py \
          /opt/plazapanel/provision_django_upload_sockets.py \
          /opt/plazapanel/provision_file_sockets.py \
          /opt/plazapanel/provision_standard_sites.py \
          /opt/plazapanel/provision_web_extract_sockets.py
chown ispconfig:ispconfig \
    /usr/local/ispconfig/interface/web/sites/plazapanel_*.php \
    /usr/local/ispconfig/interface/web/sites/templates/plazapanel_*.htm \
    /usr/local/ispconfig/interface/web/sites/lib/menu.d/plazapanel.menu.php
chmod 750 /usr/local/ispconfig/interface/web/sites/plazapanel_*.php \
          /usr/local/ispconfig/interface/web/sites/templates/plazapanel_*.htm \
          /usr/local/ispconfig/interface/web/sites/lib/menu.d/plazapanel.menu.php
note "files installed"

# ------------------------------------------------------------ php lint
note "linting installed PHP files"
for f in /usr/local/ispconfig/interface/web/sites/plazapanel_*.php \
         /usr/local/ispconfig/interface/web/sites/lib/menu.d/plazapanel.menu.php \
         /opt/plazapanel/build_registry.php; do
    php -l "$f" >/dev/null || fail "php -l failed: $f"
done
note "PHP lint passed"

# --------------------------------------------------------- py compile
note "compiling installed Python files"
python3 -m compileall -q /opt/plazapanel \
    || fail "python compile of /opt/plazapanel failed"
note "Python compile passed"

# ---------------------------------------------------------- db migrate
note "checking DB migration (web_domain.plazapanel_django_enabled)"
HAS_COLUMN=$(mysql -N -e "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS \
    WHERE TABLE_SCHEMA='dbispconfig' AND TABLE_NAME='web_domain' \
    AND COLUMN_NAME='plazapanel_django_enabled';") \
    || fail "cannot query INFORMATION_SCHEMA"
if [ "$HAS_COLUMN" = "0" ]; then
    note "column missing, running migration sql/001_django_hosting.sql"
    mysql dbispconfig < "$STAGING/sql/001_django_hosting.sql" \
        || fail "DB migration failed"
else
    note "column already present, migration skipped (idempotent)"
fi
HAS_COLUMN=$(mysql -N -e "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS \
    WHERE TABLE_SCHEMA='dbispconfig' AND TABLE_NAME='web_domain' \
    AND COLUMN_NAME='plazapanel_django_enabled';") \
    || fail "cannot re-query INFORMATION_SCHEMA"
[ "$HAS_COLUMN" = "1" ] || fail "column still missing after migration"
note "DB column present"

# -------------------------------------------------- registry + provision
note "rebuilding website registry"
php /opt/plazapanel/build_registry.php \
    || fail "build_registry.php failed"
note "running website reconciliation (core provisioners)"
python3 /opt/plazapanel/reconcile_websites.py \
    || fail "reconcile_websites.py failed"
note "provisioning Django units for enabled sites"
python3 /opt/plazapanel/provision_django_sockets.py --apply \
    || fail "provision_django_sockets.py failed"
python3 /opt/plazapanel/provision_django_upload_sockets.py --apply \
    || fail "provision_django_upload_sockets.py failed"
python3 /opt/plazapanel/provision_django_extract_sockets.py --apply \
    || fail "provision_django_extract_sockets.py failed"
note "reconciling Django service states"
python3 /opt/plazapanel/reconcile_django_services.py --apply \
    || fail "reconcile_django_services.py failed"

# --------------------------------------------------- restart (affected)
note "reloading systemd and enabling reconcile timer"
systemctl daemon-reload || fail "daemon-reload failed"
# Restart the persistent socket daemons so they pick up the new
# code: they import their worker modules once at start and keep
# them in memory, so a deploy without a restart leaves stale code
# serving (the Dec 6 hosting suite proved this). try-restart only
# touches units that are already active; the per-connection
# upload/extract workers spawn fresh per connection and need none.
# One batched call: a single systemctl invocation on panel takes
# seconds, so one call per unit would blow the install timeout.
note "restarting persistent PlazaPanel socket daemons (new code)"
# Template (@.service) units are per-connection workers that spawn
# fresh per connection and need no restart; systemctl also refuses
# to restart a template without an instance name, so they are
# filtered out of the list.
DAEMON_UNITS=$(ls /etc/systemd/system/plazapanel-file-*.service \
    /etc/systemd/system/plazapanel-django-*.service \
    /etc/systemd/system/plazapanel-shell-*.service 2>/dev/null \
    | xargs -n1 basename 2>/dev/null | grep -v '@' | sort -u)
if [ -n "$DAEMON_UNITS" ]; then
    # shellcheck disable=SC2086
    systemctl try-restart $DAEMON_UNITS \
        || fail "cannot restart PlazaPanel socket daemons"
fi
systemctl enable --now plazapanel-reconcile.timer \
    || fail "cannot enable plazapanel-reconcile.timer"
systemctl enable --now plazapanel-trash-expiry.timer \
    || fail "cannot enable plazapanel-trash-expiry.timer"
note "graceful Apache reload (ISPConfig interface)"
systemctl reload apache2 || fail "apache2 reload failed"
note "restarts complete (systemd, reconcile timer, apache2 reload only)"

# -------------------------------------------------------------- verify
note "running end-to-end verification"
VERIFY="$STAGING/deploy/verify_plazapanel.py"
[ -f "$VERIFY" ] || fail "verify script missing from staging"
FAILURES=0

run_check() { # run_check <label> <command...>
    local label="$1"; shift
    if "$@" > /tmp/plazapanel-verify-check.log 2>&1; then
        note "VERIFY PASS: $(cat /tmp/plazapanel-verify-check.log)"
    else
        echo "VERIFY FAIL: $label: $(cat /tmp/plazapanel-verify-check.log)" >&2
        FAILURES=$((FAILURES + 1))
    fi
}

run_check "sockets" python3 "$VERIFY" sockets
run_check "login" python3 "$VERIFY" login
run_check "sites" python3 "$VERIFY" sites
run_check "menu" python3 "$VERIFY" menu

# Per-site socket checks, driven by the freshly built registry.
for entry in $(python3 -c "
import json
reg = json.load(open('/etc/plazapanel/website-registry.json'))
for s in reg['sites'].values():
    print(s['user'])
"); do
    run_check "list-$entry" runuser -u ispconfig -- python3 "$VERIFY" list \
        --socket "/run/plazapanel-file-$entry.sock" --directory web
    run_check "upload-refused-$entry" runuser -u ispconfig -- python3 "$VERIFY" upload-refused \
        --socket "/run/plazapanel-upload-$entry.sock" --directory web \
        --filename pp-b5-verify.php
    run_check "connect-denied-$entry" runuser -u www-data -- python3 "$VERIFY" connect-denied \
        --socket "/run/plazapanel-file-$entry.sock"
done

if [ "$FAILURES" -ne 0 ]; then
    fail "$FAILURES verification check(s) failed; state is installed but NOT verified. Roll back with: lxc restore <target> <snapshot>"
fi

note "ALL VERIFICATION CHECKS PASSED"
note "backup: $BACKUP_DIR"
echo "PLAZAPANEL DEPLOY OK release=$RELEASE timestamp=$TIMESTAMP"
exit 0
