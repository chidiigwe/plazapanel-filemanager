#!/bin/bash
# PlazaPanel deploy — host side.
#
# Installs PlazaPanel from a release tarball onto an LXD container.
# Runs on the LXD host as root (it needs `lxc`). The runnable copy
# lives on the host at /root/plazapanel-deploy.sh; the same file is
# kept in the file-manager repo under deploy/ and as a stored copy in
# the hosting container at /root/plazapanel-deploy.sh.
#
# Usage:
#   plazapanel-deploy.sh --tarball FILE [--target hosting|panel] [--dry-run]
#
# Default target is `hosting`. Target `panel` is refused unless the
# --target panel flag is passed AND a fresh LXD snapshot was just taken
# by this run (the script takes it immediately before any change and
# verifies it is listed; if the snapshot fails, the deploy aborts).
#
# Flow: snapshot target -> push tarball -> run install_in_target.sh
# inside the container -> verify -> report. On failure the script
# stops and prints the exact snapshot-restore command; it never
# restores automatically.
#
# LXD quirk: `lxc snapshot` and long `lxc exec` calls hang when run in
# the foreground (the client waits on the websocket/API). Every such
# call below runs detached via setsid and is polled through a log file.

set -u

TARBALL=""
TARGET="hosting"
DRY_RUN=0

while [ $# -gt 0 ]; do
    case "$1" in
        --tarball) TARBALL="$2"; shift 2 ;;
        --target)  TARGET="$2"; shift 2 ;;
        --dry-run) DRY_RUN=1; shift ;;
        *) echo "ERROR: unknown argument: $1" >&2; exit 2 ;;
    esac
done

[ -n "$TARBALL" ] || { echo "ERROR: --tarball FILE is required" >&2; exit 2; }
[ -f "$TARBALL" ] || { echo "ERROR: tarball not found: $TARBALL" >&2; exit 2; }
case "$TARGET" in
    hosting|panel) ;;
    *) echo "ERROR: unknown target: $TARGET (hosting|panel)" >&2; exit 2 ;;
esac
command -v lxc >/dev/null 2>&1 || {
    echo "ERROR: lxc not found; run this script on the LXD host" >&2; exit 2; }

TIMESTAMP=$(date +%Y%m%d-%H%M%S)
SNAPSHOT="pre-plazapanel-deploy-$TIMESTAMP"
RELEASE=$(basename "$TARBALL" .tar.gz)
WORKDIR="/tmp/plazapanel-deploy-$TIMESTAMP"

fail() { echo "ERROR: $*" >&2; exit 1; }
note() { echo "INFO: $*"; }

# run_detached <logfile> <timeout-secs> <job-script>
# Runs a job script detached via setsid (LXD foreground hang workaround)
# and waits until it writes the __PLAZAPANEL_DONE marker to the log.
run_detached() {
    local log="$1" timeout_s="$2" job="$3"
    rm -f "$log"
    setsid bash -c "bash '$job' > '$log' 2>&1; echo __PLAZAPANEL_DONE rc=\$? >> '$log'" \
        < /dev/null > /dev/null 2>&1 &
    local waited=0
    while [ $waited -lt "$timeout_s" ]; do
        sleep 2; waited=$((waited + 2))
        grep -q __PLAZAPANEL_DONE "$log" 2>/dev/null && return 0
    done
    echo "ERROR: timed out after ${timeout_s}s waiting for: $job (log: $log)" >&2
    return 1
}

# job_rc <logfile>: exit code recorded by run_detached's marker.
job_rc() { grep __PLAZAPANEL_DONE "$1" 2>/dev/null | sed 's/.*rc=//'; }

mkdir -p "$WORKDIR" || fail "cannot create $WORKDIR"
note "PlazaPanel deploy release=$RELEASE target=$TARGET timestamp=$TIMESTAMP"
[ "$DRY_RUN" = 1 ] && note "DRY RUN: no changes will be made"

# ------------------------------------------------------------ snapshot
# The snapshot is taken by this run, immediately before any change.
# That is what satisfies the "snapshot was just taken" condition for
# the panel target; the --target panel flag is the other half.
if [ "$DRY_RUN" = 1 ]; then
    note "DRY RUN: would snapshot $TARGET as $SNAPSHOT"
else
    cat > "$WORKDIR/job-snapshot.sh" <<EOF
lxc snapshot "$TARGET" "$SNAPSHOT"
lxc info "$TARGET" | grep -F "$SNAPSHOT"
EOF
    note "snapshotting $TARGET as $SNAPSHOT"
    run_detached "$WORKDIR/snapshot.log" 300 "$WORKDIR/job-snapshot.sh" \
        || fail "snapshot step did not complete; see $WORKDIR/snapshot.log"
    [ "$(job_rc "$WORKDIR/snapshot.log")" = "0" ] \
        || fail "snapshot failed; see $WORKDIR/snapshot.log. Deploy aborted, nothing changed."
    note "snapshot verified: $SNAPSHOT"
fi
RESTORE_CMD="lxc restore $TARGET $SNAPSHOT"
note "rollback command if anything fails: $RESTORE_CMD"

# --------------------------------------------------------- push tarball
if [ "$DRY_RUN" = 1 ]; then
    note "DRY RUN: would push $TARBALL into $TARGET and install"
    note "DRY RUN: target=$TARGET snapshot would be $SNAPSHOT"
    exit 0
fi
note "pushing tarball into $TARGET"
lxc file push "$TARBALL" "$TARGET/tmp/plazapanel-release.tar.gz" \
    || fail "lxc file push failed. Target unchanged. Roll back not needed; snapshot $SNAPSHOT retained."

# ------------------------------------------------------- run installer
# The installer runs INSIDE the container: the job script below runs
# on the host (detached, see run_detached), and its only command is
# one `lxc exec` into the target. (An earlier revision extracted the
# tarball on the host by mistake and failed immediately.)
cat > "$WORKDIR/job-install.sh" <<EOF
lxc exec "$TARGET" -- bash -c 'STAGING="/tmp/plazapanel-release-$TIMESTAMP"; rm -rf "\$STAGING"; mkdir -p "\$STAGING"; tar xzf /tmp/plazapanel-release.tar.gz -C "\$STAGING" && bash "\$STAGING/deploy/install_in_target.sh" --staging "\$STAGING" --timestamp "$TIMESTAMP" --release "$RELEASE"'
EOF
note "running in-target installer (this takes a few minutes)"
run_detached "$WORKDIR/install.log" 900 "$WORKDIR/job-install.sh" \
    || fail "installer did not complete within 15 minutes; see $WORKDIR/install.log. Roll back with: $RESTORE_CMD"
cat "$WORKDIR/install.log"
[ "$(job_rc "$WORKDIR/install.log")" = "0" ] \
    || fail "installer failed; see $WORKDIR/install.log. Roll back with: $RESTORE_CMD"

note "PLAZAPANEL DEPLOY OK release=$RELEASE target=$TARGET snapshot=$SNAPSHOT"
note "Backup inside container: /root/plazapanel-deploy-backups/$TIMESTAMP"
note "Rollback if needed: $RESTORE_CMD"
exit 0
