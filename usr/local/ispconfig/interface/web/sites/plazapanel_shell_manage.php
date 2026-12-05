<?php
/*
 * PlazaPanel Shell Browser — actions.
 *
 * One file root per website, shared with the File Manager.
 * All operations are validated here, then independently
 * checked by the gateway and the filesystem worker.
 * Uploads and extractions go to the per-website
 * upload/extract sockets, rooted at web/ and django/,
 * exactly as the File Manager uses them.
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
    echo '<title>PlazaPanel Shell Browser</title>';
    echo '<style>body{font:16px Arial,sans-serif;';
    echo 'max-width:650px;margin:60px auto;padding:20px}';
    echo 'button{padding:12px 22px;cursor:pointer}</style>';
    echo '</head><body><h2>PlazaPanel Shell Browser</h2>';
    echo '<p>' . $safe . '</p>';
    echo '<button onclick="history.back()">Return to Shell Browser</button>';
    echo '</body></html>';
    exit;
}

function pp_shell_gateway_request($data) {
    $socket = @stream_socket_client(
        'unix:///run/plazapanel-shell-gateway.sock',
        $errno, $error, 5
    );

    if ($socket === false) {
        return null;
    }

    stream_set_timeout($socket, 45);

    $payload = json_encode($data) . "\n";
    $sent = 0;

    while ($sent < strlen($payload)) {
        $written = @fwrite(
            $socket, substr($payload, $sent)
        );

        if ($written === false || $written === 0) {
            fclose($socket);
            return null;
        }

        $sent += $written;
    }

    $raw = '';
    $limit = 12 * 1024 * 1024;

    while (strlen($raw) <= $limit) {
        $chunk = @fgets($socket, 65536);

        if ($chunk === false || $chunk === '') {
            break;
        }

        $raw .= $chunk;

        if (substr($raw, -1) === "\n") {
            break;
        }
    }

    $meta = stream_get_meta_data($socket);
    fclose($socket);

    return (!$meta['timed_out'] && is_string($raw)
        && strlen($raw) <= $limit + 1)
        ? json_decode($raw, true) : null;
}

function pp_valid_name($name) {
    // Same rule as the File Manager create form and the
    // gateway: a leading dot is allowed (.htaccess), only
    // the reserved names are refused.
    return is_string($name)
        && strlen($name) >= 1
        && strlen($name) <= 255
        && $name !== '.'
        && $name !== '..'
        && $name !== '.ssh'
        && $name !== '.plazapanel-trash'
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
        // Directory paths never start with a dot, as in the
        // File Manager; file names may (see pp_valid_name).
        if (!pp_valid_name($part) ||
            $part[0] === '.' ||
            $part === '.ssh' ||
            $part === '.plazapanel-trash') {
            return false;
        }
    }

    return true;
}

/*
 * Map a website-root-relative directory to the relative
 * directory the upload/extract sockets expect, or null
 * outside web/ and django/. Returns array($relative, $is_django).
 * Same rule as the File Manager: uploads and extractions are
 * available inside web/ or django/ only.
 */
function pp_shell_socket_dir($dir) {
    if ($dir === 'web') {
        return array('', false);
    }

    if (strpos($dir, 'web/') === 0) {
        return array(substr($dir, 4), false);
    }

    if ($dir === 'django') {
        return array('', true);
    }

    if (strpos($dir, 'django/') === 0) {
        return array(substr($dir, 7), true);
    }

    return null;
}

if (
    $_SERVER['REQUEST_METHOD'] === 'GET' &&
    isset($_GET['download'])
) {
    // Read-only download. The ISPConfig session and module
    // permission are checked above, and the account is
    // resolved through record-level authorization below;
    // no state changes, so no CSRF token is required.
    $id = filter_var(
        $_GET['shell_user_id'] ?? null,
        FILTER_VALIDATE_INT,
        array('options' => array('min_range' => 1))
    );

    $account = pp_shell_resolve_account($app, $id);

    if (!$account) {
        pp_fail('SSH account not authorized.');
    }

    $dir = $_GET['directory'] ?? '';

    if ($dir === 'home') {
        $dir = '';
    }

    $filename = $_GET['download'] ?? null;

    if (!pp_valid_dir($dir) || !pp_valid_name($filename)) {
        pp_fail('Invalid download request.');
    }

    $result = pp_shell_gateway_request(array(
        'username' => $account['username'],
        'operation' => 'download_file',
        'directory' => $dir,
        'filename' => $filename
    ));

    if (!is_array($result) ||
        ($result['ok'] ?? false) !== true ||
        !is_string($result['content'] ?? null) ||
        ($result['filename'] ?? null) !== $filename) {
        pp_fail('File download failed.');
    }

    $content = base64_decode($result['content'], true);

    if ($content === false ||
        strlen($content) !== (int)($result['size'] ?? -1)) {
        pp_fail('File download failed.');
    }

    while (ob_get_level() > 0) {
        ob_end_clean();
    }

    header('Content-Type: application/octet-stream');
    header('Content-Disposition: attachment; filename="'
        . str_replace('"', '', $filename) . '"');
    header('Content-Length: ' . strlen($content));
    header('Cache-Control: private, no-store');
    header('X-Content-Type-Options: nosniff');

    echo $content;
    exit;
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
    pp_fail('Invalid directory.');
}

// 'home' is the website root itself, as in the File Manager.
if ($dir === 'home') {
    $dir = '';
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
    'trash_restore',
    'trash_purge_files',
    'upload_file',
    'extract_zip',
    'edit_save'
);

if (!is_string($action) ||
    !in_array($action, $allowed, true)) {
    pp_fail('Unsupported operation.');
}

$system_user = (string)($account['system_user'] ?? '');

if (!preg_match('/\Aweb[1-9][0-9]*\z/D', $system_user)) {
    pp_fail('Invalid website upload identity.');
}

// Uploads go to the per-website upload socket, rooted at
// web/ or django/, exactly as the File Manager sends them.
// The executable-upload policy is enforced by that worker.
if ($action === 'upload_file') {
    $socket_dir = pp_shell_socket_dir($dir);

    if ($socket_dir === null) {
        pp_fail('Uploads are available inside web/ or django/.');
    }

    list($socket_relative, $is_django) = $socket_dir;

    if (
        !isset($_FILES['pp_upload']) ||
        !is_array($_FILES['pp_upload']) ||
        is_array($_FILES['pp_upload']['name'] ?? null)
    ) {
        pp_fail('No valid upload was received.');
    }

    $file = $_FILES['pp_upload'];

    if (($file['error'] ?? UPLOAD_ERR_NO_FILE) !== UPLOAD_ERR_OK) {
        pp_fail(
            'PHP rejected the upload. Code: ' .
            (int)($file['error'] ?? UPLOAD_ERR_NO_FILE)
        );
    }

    $name = $file['name'] ?? null;
    $size = $file['size'] ?? null;
    $temp = $file['tmp_name'] ?? null;

    $valid = is_string($name) &&
        $name !== '' &&
        $name !== '.' &&
        $name !== '..' &&
        strlen($name) <= 255 &&
        !preg_match('~[\\\\/\\x00-\\x1f\\x7f]~', $name) &&
        is_int($size) &&
        $size >= 0 &&
        $size <= 500 * 1024 * 1024 &&
        is_string($temp) &&
        is_uploaded_file($temp);

    if (!$valid) {
        pp_fail('Invalid filename or file exceeds 500 MB.');
    }

    $checksum = hash_file('sha256', $temp);
    $length = filesize($temp);
    $source = @fopen($temp, 'rb');

    $upload_socket = 'unix:///run/plazapanel-' .
        ($is_django ? 'django-upload-' : 'upload-') .
        $system_user . '.sock';

    $conn = @stream_socket_client(
        $upload_socket,
        $errno,
        $errstr,
        5
    );

    if (
        $conn === false ||
        $source === false ||
        $length !== $size ||
        !is_string($checksum)
    ) {
        if (is_resource($conn)) fclose($conn);
        if (is_resource($source)) fclose($source);

        pp_fail('Upload service unavailable or invalid input.');
    }

    stream_set_timeout($conn, 900);

    $header = json_encode(array(
        'directory' => $socket_relative,
        'filename' => $name,
        'size' => $size,
        'sha256' => $checksum
    ));

    $header_ok = is_string($header) && strlen($header) <= 4096;
    $sent_header = $header_ok
        ? @fwrite($conn, $header . "\n") : false;
    $copied = $sent_header === ($header_ok ? strlen($header) + 1 : 0)
        ? @stream_copy_to_stream($source, $conn, $size)
        : false;

    fclose($source);

    $raw = $copied === $size ? @fgets($conn, 16384) : false;
    $meta = stream_get_meta_data($conn);
    fclose($conn);

    $reply = (!$meta['timed_out'] && is_string($raw))
        ? json_decode($raw, true) : null;

    if (!is_array($reply) ||
        ($reply['ok'] ?? false) !== true ||
        ($reply['filename'] ?? null) !== $name) {
        pp_fail(
            is_array($reply) && is_string($reply['error'] ?? null)
                ? $reply['error']
                : 'Upload failed.'
        );
    }

    pp_fail('File uploaded successfully.', true);
}

// Extractions go to the per-website extract socket, rooted
// at web/ or django/, exactly as the File Manager sends them.
if ($action === 'extract_zip') {
    $socket_dir = pp_shell_socket_dir($dir);

    if ($socket_dir === null) {
        pp_fail('Extraction is available inside web/ or django/.');
    }

    list($socket_relative, $is_django) = $socket_dir;

    $archive = $_POST['archive_name'] ?? null;
    $destination = $_POST['destination_name'] ?? null;

    $valid_archive =
        is_string($archive) &&
        preg_match(
            '/\A[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\.zip\z/iD',
            $archive
        );

    $valid_destination =
        is_string($destination) &&
        preg_match(
            '/\A[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\z/D',
            $destination
        ) &&
        $destination[0] !== '.';

    if (!$valid_archive || !$valid_destination) {
        pp_fail('Select one ZIP and enter a valid new folder name.');
    }

    $extract_socket = 'unix:///run/plazapanel-' .
        ($is_django ? 'django-extract-' : 'extract-') .
        $system_user . '.sock';

    $request_json = json_encode(array(
        'archive' => $archive,
        'destination' => $destination,
        'directory' => $socket_relative
    ));

    $conn = @stream_socket_client(
        $extract_socket,
        $errno,
        $errstr,
        5
    );

    if ($conn === false) {
        pp_fail('ZIP extraction service is unavailable.');
    }

    stream_set_timeout($conn, 900);

    $expected = strlen($request_json) + 1;
    $written = @fwrite($conn, $request_json . "\n");
    $raw = $written === $expected
        ? @fgets($conn, 8192) : false;
    $meta = stream_get_meta_data($conn);
    fclose($conn);

    $reply = (!$meta['timed_out'] && is_string($raw))
        ? json_decode($raw, true) : null;

    if (!is_array($reply) ||
        ($reply['ok'] ?? false) !== true ||
        ($reply['destination'] ?? null) !== $destination) {
        pp_fail(
            is_array($reply) && is_string($reply['error'] ?? null)
                ? $reply['error']
                : 'ZIP extraction failed or timed out.'
        );
    }

    pp_fail('ZIP extracted successfully.', true);
}

$request = array(
    'username' => $account['username'],
    'operation' => $action,
    'directory' => $dir
);

// Trash items live at the website root; the directory
// submitted with the trash form is ignored.
if ($action === 'trash_restore') {
    $item_id = $_POST['item_id'] ?? null;

    if (!is_string($item_id) ||
        strlen($item_id) !== 32 ||
        strspn($item_id, '0123456789abcdef') !== 32) {
        pp_fail('Invalid trash item.');
    }

    $request['directory'] = '';
    $request['item_id'] = $item_id;
}

if ($action === 'trash_purge_files') {
    $item_ids = $_POST['item_ids'] ?? null;

    if (!is_array($item_ids) ||
        count($item_ids) < 1 ||
        count($item_ids) > 50) {
        pp_fail('Select between 1 and 50 trash items.');
    }

    foreach ($item_ids as $item_id) {
        if (!is_string($item_id) ||
            strlen($item_id) !== 32 ||
            strspn($item_id, '0123456789abcdef') !== 32) {
            pp_fail('Invalid trash item.');
        }
    }

    if (count(array_unique($item_ids)) !== count($item_ids)) {
        pp_fail('Duplicate trash selection.');
    }

    $request['directory'] = '';
    $request['item_ids'] = array_values($item_ids);
}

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

$result = pp_shell_gateway_request($request);

if (!is_array($result) ||
    ($result['ok'] ?? false) !== true) {

    error_log(
        'PlazaPanel Shell Browser action failed: ' .
        json_encode(array(
            'operation' => $action,
            'shell_user_id' => $id,
            'directory' => $dir,
            'gateway_response' => $result
        ))
    );

    pp_fail('File operation failed. Check the server error log.');
}

pp_fail('Operation completed successfully.', true);
