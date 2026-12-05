<?php
/*
 * PlazaPanel 0.9.32
 * Read-only ISPConfig website permission checks.
 *
 * Runs inside the hosting container as root.
 * This does not replace authenticated browser-session testing.
 */

if (PHP_SAPI !== 'cli' || posix_geteuid() !== 0) {
    fwrite(STDERR, "Root CLI required.\n");
    exit(1);
}

require '/usr/local/ispconfig/server/lib/config.inc.php';
require '/usr/local/ispconfig/server/lib/app.inc.php';

$app->uses('db');

$sites = $app->db->queryAllRecords(
    "SELECT domain_id, domain, server_id, sys_userid,
            sys_groupid, sys_perm_user, sys_perm_group,
            sys_perm_other, system_user, active
     FROM web_domain
     WHERE domain_id IN (1, 2)"
);

$passed = 0;
$failed = 0;

function check_result($condition, $description) {
    global $passed, $failed;

    if ($condition) {
        echo "PASS: $description\n";
        $passed++;
    } else {
        echo "FAIL: $description\n";
        $failed++;
    }
}

check_result(count($sites) === 2, 'Both development websites exist');

foreach ($sites as $site) {
    $domain = $site['domain'];

    check_result(
        (int)$site['server_id'] === 1,
        "$domain belongs to server 1"
    );

    check_result(
        $site['active'] === 'y',
        "$domain is active"
    );

    check_result(
        (int)$site['sys_groupid'] === 2 &&
        strpos($site['sys_perm_group'], 'r') !== false,
        "$domain is readable by client group 2"
    );

    check_result(
        strpos($site['sys_perm_other'], 'r') === false,
        "$domain has no other-user read permission"
    );

    check_result(
        in_array($site['system_user'], ['web1', 'web2'], true),
        "$domain has an expected filesystem identity"
    );
}

echo "\nPassed: $passed\n";
echo "Failed: $failed\n";

exit($failed === 0 ? 0 : 1);
