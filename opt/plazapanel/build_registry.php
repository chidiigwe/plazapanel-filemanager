<?php
/*
 * PlazaPanel 0.9.37
 * Administrative website registry generator.
 *
 * Run locally as root on the ISPConfig hosting server.
 * Never expose through the web interface.
 */

if (PHP_SAPI !== 'cli' || posix_geteuid() !== 0) {
    fwrite(STDERR, "Root CLI execution required.\n");
    exit(1);
}

require_once '/usr/local/ispconfig/server/lib/config.inc.php';
require_once '/usr/local/ispconfig/server/lib/app.inc.php';

$app->uses('db');

$localServer = (int)$conf['server_id'];

$records = $app->db->queryAllRecords(
    "SELECT domain_id, server_id, domain, document_root,
            system_user, system_group,
             plazapanel_django_enabled
     FROM web_domain
     WHERE server_id = ?
       AND type = 'vhost'
       AND parent_domain_id = 0
       AND active = 'y'
     ORDER BY domain_id",
    $localServer
);

$sites = [];

foreach (($records ?: []) as $site) {
    $id = (int)$site['domain_id'];
    $user = $site['system_user'];
    $group = $site['system_group'];

    if (!preg_match('/^[a-z_][a-z0-9_-]*$/i', $user) ||
        !preg_match('/^[a-z_][a-z0-9_-]*$/i', $group)) {
        fwrite(STDERR, "Skipping invalid account for website $id\n");
        continue;
    }

    $account = posix_getpwnam($user);
    $groupInfo = posix_getgrnam($group);

    // The registry root is the site root itself (the document root).
    // It is ISPConfig-owned (root); the identity anchor is the web/
    // docroot inside it, which must belong to the website's user.
    $root = realpath(
        rtrim($site['document_root'], '/')
    );

    if (!$account || !$groupInfo || !$root ||
        !is_dir($root) ||
        !preg_match(
            '~^/var/www/clients/client[0-9]+/web[0-9]+$~',
            $root
        )) {
        fwrite(STDERR, "Skipping invalid filesystem mapping $id\n");
        continue;
    }

    $webRoot = realpath($root . '/web');

    if (!$webRoot ||
        !is_dir($webRoot) ||
        !preg_match(
            '~^/var/www/clients/client[0-9]+/web[0-9]+/web$~',
            $webRoot
        )) {
        fwrite(STDERR, "Skipping invalid document root $id\n");
        continue;
    }

    $stat = stat($root);
    $webStat = stat($webRoot);

    if (!$stat ||
        $stat['uid'] !== 0 ||
        !$webStat ||
        $webStat['uid'] !== $account['uid'] ||
        $webStat['gid'] !== $groupInfo['gid'] ||
        $account['uid'] === 0 ||
        $groupInfo['gid'] === 0) {
        fwrite(STDERR, "Skipping ownership mismatch $id\n");
        continue;
    }

    $sites[(string)$id] = [
        'domain_id' => $id,
        'server_id' => $localServer,
        'domain' => $site['domain'],
        'user' => $user,
        'group' => $group,
        'root' => $root,
        'django_enabled' =>
            $site['plazapanel_django_enabled'] === 'y'
    ];
}

$registry = [
    'version' => 1,
    'server_id' => $localServer,
    'generated_at' => gmdate('c'),
    // Sites are keyed by domain ID and the registry contract requires
    // a JSON object; an empty PHP array would encode as [] instead of
    // {}, which the registry readers reject, so cast to object.
    'sites' => (object)$sites
];

$directory = '/etc/plazapanel';
$destination = $directory . '/website-registry.json';

if (!is_dir($directory)) {
    mkdir($directory, 0700, true);
}

$directoryStat = stat($directory);
if (!$directoryStat ||
    $directoryStat['uid'] !== 0 ||
    is_link($directory) ||
    (fileperms($directory) & 0077) !== 0) {
    fwrite(STDERR, "Registry directory permissions are unsafe.\n");
    exit(1);
}

if (is_link($destination)) {
    fwrite(STDERR, "Registry destination is a symbolic link.\n");
    exit(1);
}

$json = json_encode(
    $registry,
    JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR
);

$tmp = tempnam($directory, '.registry-');
if (!$tmp) {
    throw new RuntimeException('Cannot create registry temporary file.');
}

try {
    chmod($tmp, 0600);
    if (file_put_contents($tmp, $json . "\n") === false) {
        throw new RuntimeException('Cannot write registry.');
    }

    rename($tmp, $destination);
    chmod($destination, 0600);
} finally {
    if (file_exists($tmp)) {
        unlink($tmp);
    }
}

echo "PlazaPanel website registry generated.\n";
echo "Server ID: $localServer\n";
echo "Registered websites: " . count($sites) . "\n";
