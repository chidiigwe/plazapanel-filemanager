<?php
/*
 * PlazaPanel SSH File Manager — restricted pilot actions.
 * All operations are independently checked by the gateway.
 */

require_once '../../lib/config.inc.php';
require_once '../../lib/app.inc.php';
require_once __DIR__ . '/plazapanel_shell_accounts.inc.php';

$app->auth->check_module_permissions('sites');

function pp_fail($message, $success = false) {
    global $app;

    if (strtolower(
        $_SERVER['HTTP_X_REQUESTED_WITH'] ?? ''
    ) === 'xmlhttprequest') {

        $token = $app->auth->csrf_token_get(
            'plazapanel_shell_manage'
        );

        http_response_code($success ? 200 : 400);
        header('Content-Type: application/json; charset=utf-8');
        header('Cache-Control: no-store');
        header('X-Content-Type-Options: nosniff');

        echo json_encode(array(
            'ok' => $success,
            'message' => $message,
            'csrf_id' => $token['csrf_id'],
            'csrf_key' => $token['csrf_key']
        ));
        exit;
    }

    http_response_code($success ? 200 : 400);
    header('Content-Type: text/html; charset=utf-8');
    header('Cache-Control: no-store');
    header('X-Content-Type-Options: nosniff');

    $safe = htmlspecialchars(
        $message, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8'
    );

    echo '<!doctype html><html><head><meta charset="utf-8">';
    echo '<title>PlazaPanel File Manager</title>';
    echo '<style>body{font:16px Arial,sans-serif;';
    echo 'max-width:650px;margin:60px auto;padding:20px}';
    echo 'button{padding:12px 22px;cursor:pointer}</style>';
    echo '</head><body><h2>PlazaPanel File Manager</h2>';
    echo '<p>' . $safe . '</p>';
    echo '<button onclick="history.back()">Return to File Manager</button>';
    echo '</body></html>';
    exit;
}

function pp_valid_name($name) {
    return is_string($name)
        && strlen($name) >= 1
        && strlen($name) <= 255
        && $name !== '.'
        && $name !== '..'
        && $name[0] !== '.'
        && strpos($name, '/') === false
        && strpos($name, '\\') === false
        && strpos($name, chr(0)) === false;
}

function pp_valid_dir($dir) {
    if (!is_string($dir) || strlen($dir) > 2048) {
        return false;
    }

    if ($dir === '') {
        return true;
    }

    $parts = explode('/', $dir);

    if (count($parts) > 32) {
        return false;
    }

    foreach ($parts as $part) {
        if (!pp_valid_name($part) ||
            $part === '.ssh' ||
            $part === '.plazapanel-trash') {
            return false;
        }
    }

    return true;
}

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    pp_fail('POST required.');
}

// The ISPConfig session and module permission are checked above.
$app->auth->csrf_token_check('POST');



$id = filter_var(
    $_POST['shell_user_id'] ?? null,
    FILTER_VALIDATE_INT,
    array('options' => array('min_range' => 1))
);

$account = pp_shell_resolve_account($app, $id);

if (!$account) {
    pp_fail('SSH account not authorized.');
}

$dir = $_POST['directory'] ?? '';

if (!pp_valid_dir($dir)) {
    pp_fail('Invalid pilot workspace directory.');
}

$action = $_POST['operation'] ?? '';

$allowed = array(
    'create_folder',
    'create_file',
    'rename_item',
    'copy_selected',
    'move_selected',
    'zip_selected',
    'trash_selected',
    'edit_save'
);

if (!is_string($action) ||
    !in_array($action, $allowed, true)) {
    pp_fail('Unsupported operation.');
}

$request = array(
    'username' => $account['username'],
    'operation' => $action,
    'directory' => $dir
);

if ($action === 'create_folder' ||
    $action === 'create_file') {

    $name = $_POST['name'] ?? null;

    if (!pp_valid_name($name)) {
        pp_fail('Invalid filename or folder name.');
    }

    $request['name'] = $name;
}

if ($action === 'rename_item') {
    $old = $_POST['old_name'] ?? null;
    $new = $_POST['new_name'] ?? null;

    if (!pp_valid_name($old) || !pp_valid_name($new)) {
        pp_fail('Invalid rename request.');
    }

    $request['old_name'] = $old;
    $request['new_name'] = $new;
}

if (in_array($action, array(
    'copy_selected', 'move_selected',
    'zip_selected', 'trash_selected'
), true)) {

    $names = $_POST['selected'] ?? null;

    if (!is_array($names) ||
        count($names) < 1 ||
        count($names) > 50) {
        pp_fail('Select between 1 and 50 items.');
    }

    foreach ($names as $name) {
        if (!pp_valid_name($name)) {
            pp_fail('Invalid selected item.');
        }
    }

    if (count(array_unique($names)) !== count($names)) {
        pp_fail('Duplicate selection.');
    }

    $request['names'] = array_values($names);

    if ($action === 'copy_selected' ||
        $action === 'move_selected') {

        $destination = $_POST['destination'] ?? '';

        if (!pp_valid_dir($destination)) {
            pp_fail('Invalid destination directory.');
        }

        $request['destination'] = $destination;
    }

    if ($action === 'zip_selected') {
        $archive = $_POST['archive_name'] ?? '';

        if (!is_string($archive) ||
            !preg_match(
                '/\A[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.zip\z/D',
                $archive
            )) {
            pp_fail('Invalid ZIP filename.');
        }

        $request['destination'] = $archive;
    }
}

if ($action === 'edit_save') {
    $name = $_POST['name'] ?? null;
    $content = $_POST['content'] ?? null;
    $version = $_POST['version'] ?? null;
    $inode = filter_var(
        $_POST['inode'] ?? null,
        FILTER_VALIDATE_INT,
        array('options' => array('min_range' => 1))
    );

    if (!pp_valid_name($name) ||
        !is_string($content) ||
        strlen($content) > 512 * 1024 ||
        !is_string($version) ||
        $inode === false || $inode === null) {
        pp_fail('Invalid editor request.');
    }

    $request['name'] = $name;
    $request['content'] = $content;
    $request['version'] = $version;
    $request['inode'] = $inode;
}

$payload = json_encode($request) . "\n";

if (strlen($payload) > 2 * 1024 * 1024) {
    pp_fail('Request too large.');
}

$socket = @stream_socket_client(
    'unix:///run/plazapanel-shell-gateway.sock',
    $errno, $error, 5
);

if ($socket === false) {
    pp_fail('File Manager service unavailable.');
}

stream_set_timeout($socket, 45);

$sent = 0;
$length = strlen($payload);

while ($sent < $length) {
    $written = @fwrite($socket, substr($payload, $sent));

    if ($written === false || $written === 0) {
        break;
    }

    $sent += $written;
}

$raw = $sent === $length
    ? @fgets($socket, 65536) : false;

$meta = stream_get_meta_data($socket);
fclose($socket);

$result = (!$meta['timed_out'] && is_string($raw))
    ? json_decode($raw, true) : null;

if (!is_array($result) ||
    ($result['ok'] ?? false) !== true) {

    error_log(
        'PlazaPanel SSH File Manager action failed: ' .
        json_encode(array(
            'operation' => $action,
            'shell_user_id' => $id,
            'directory' => $dir,
            'socket_errno' => $errno,
            'socket_error' => $error,
            'timed_out' => $meta['timed_out'] ?? null,
            'gateway_response' => $result
        ))
    );

    pp_fail('File operation failed. Check the server error log.');
}

pp_fail('Operation completed successfully.', true);
