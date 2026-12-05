<?php
/*
 * Live PHP -> socket round-trip test for the PlazaPanel file manager.
 *
 * Runs as the ISPConfig PHP user (uid 1002) inside hosting:
 *
 *     runuser -u ispconfig -- php test_live_php_transport.php
 *
 * It reproduces, line for line in shape, the stream_socket_client
 * round trip that plazapanel_filemanager.php performs for a list and
 * a list_folders request (json_encode the request, fwrite it in a
 * loop, fgets one reply line, json_decode it), and checks the live
 * workers answer. It does not exercise ISPConfig session
 * authorisation; that stays a browser-session check.
 */

if (PHP_SAPI !== 'cli') {
    fwrite(STDERR, "CLI only.\n");
    exit(1);
}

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

function round_trip($socket, $request) {
    $connection = @stream_socket_client(
        'unix://' . $socket, $errno, $errstr, 5
    );
    if ($connection === false) {
        echo "FAIL: connect $socket: $errstr\n";
        return null;
    }
    stream_set_timeout($connection, 15);
    $payload = json_encode($request) . "\n";
    $sent = 0;
    $length = strlen($payload);
    while ($sent < $length) {
        $written = @fwrite($connection, substr($payload, $sent));
        if ($written === false || $written === 0) {
            break;
        }
        $sent += $written;
    }
    $raw = ($sent === $length)
        ? @fgets($connection, 65536)
        : false;
    $meta = stream_get_meta_data($connection);
    fclose($connection);
    if ($meta['timed_out'] || !is_string($raw)) {
        echo "FAIL: no reply from $socket\n";
        return null;
    }
    return json_decode($raw, true);
}

$reply = round_trip('/run/plazapanel-file-web2.sock', array(
    'operation' => 'list',
    'directory' => 'web',
    'page' => 1,
    'per_page' => 25,
));
check_result(
    is_array($reply) && ($reply['ok'] ?? false) === true,
    'PHP list over file socket'
);

$reply = round_trip('/run/plazapanel-file-web2.sock', array(
    'operation' => 'list_folders',
    'directory' => 'web',
    'page' => 1,
));
check_result(
    is_array($reply) && ($reply['ok'] ?? false) === true
    && in_array('uploads', $reply['folders'] ?? array(), true),
    'PHP list_folders over file socket'
);

$reply = round_trip('/run/plazapanel-django-web2.sock', array(
    'operation' => 'list',
    'directory' => '',
    'page' => 1,
    'per_page' => 25,
));
check_result(
    is_array($reply) && ($reply['ok'] ?? false) === true,
    'PHP list over Django socket'
);

echo "\nPassed: $passed\n";
echo "Failed: $failed\n";

exit($failed === 0 ? 0 : 1);
