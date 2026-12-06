#!/bin/bash
# Run the PlazaPanel live file-manager tests inside the hosting
# container, against the web2 test site only.
#
# Usage (as root inside hosting):
#     bash run_live_tests.sh
#
# Runs, in order:
#   1. test_live_filemanager.py as web2 (live modules in-process,
#      socket dispatch over socketpairs, shell dispatch)
#   2. test_live_sockets.py as root (real systemd sockets as uid
#      1002 / 33 / 1004, PHP transport, shell gateway)
#   3. check_client_isolation.php as root (11 DB-level checks)
#
# Exits non-zero if any suite fails. Each suite cleans up its own
# scratch artefacts; the final check verifies nothing lt-* remains.
set -u

cd /opt/plazapanel/tests || exit 2

overall=0

echo "=== 1. live modules + dispatch (as web2) ==="
runuser -u web2 -- python3 -B -m unittest -v test_live_filemanager 2>&1
[ $? -ne 0 ] && overall=1

echo "=== 2. live sockets (as root; clients as 1002/33/1004) ==="
python3 -B -m unittest -v test_live_sockets 2>&1
[ $? -ne 0 ] && overall=1

echo "=== 3. client isolation (DB-level checks) ==="
php check_client_isolation.php 2>&1
[ $? -ne 0 ] && overall=1

echo "=== 3b. PHP upload helpers (folder upload) ==="
php test_php_upload_helpers.php 2>&1
[ $? -ne 0 ] && overall=1

echo "=== 4. leftover check ==="
leftovers=$(runuser -u web2 -- python3 -B -c "
import os, sys
sys.path.insert(0, '/opt/plazapanel')
from site_trash import list_trash
left = []
for root in ('/var/www/clients/client1/web2',
             '/var/www/clients/client1/web2/django'):
    try:
        for item in list_trash(root)['items']:
            if item['name'].startswith('lt-'):
                left.append(root + ':' + item['name'])
    except Exception:
        pass
for path in ('/var/www/clients/client1/web2/web/plazapanel-live-tests',
             '/var/www/clients/client1/web2/django/plazapanel-live-tests'):
    if os.path.exists(path):
        left.append(path)
# The home/ socket tests create lt-* items directly inside the
# site's own shell-user home and clean them up in-test; flag any
# that survive a failed test.
home = '/var/www/clients/client1/web2/home/chidiigwetestingssh'
if os.path.exists(home):
    for name in os.listdir(home):
        if name.startswith('lt-'):
            left.append(home + '/' + name)
print('\n'.join(left))
" 2>/dev/null)
if [ -n "$leftovers" ]; then
    echo "LEFTOVERS:"
    echo "$leftovers"
    overall=1
else
    echo "no lt-* leftovers"
fi

if [ "$overall" -eq 0 ]; then
    echo "ALL LIVE TESTS PASSED"
else
    echo "LIVE TESTS FAILED (see above)"
fi
exit $overall
