<?php
/* Restricted PlazaPanel SSH create-folder pilot. */

require_once '../../lib/config.inc.php';
require_once '../../lib/app.inc.php';

$app->auth->check_module_permissions('sites');
$app->uses('tform');

function pp_pilot_finish($message, $success = false) {
    http_response_code($success ? 200 : 400);
    header('Content-Type: text/html; charset=utf-8');
    header('Cache-Control: no-store');
    header('X-Content-Type-Options: nosniff');

    echo '<!doctype html><html><head>';
    echo '<meta charset="utf-8">';
    echo '<title>PlazaPanel Folder Creation</title>';
    echo '</head><body style="font-family:sans-serif;padding:30px">';
    echo '<h2>PlazaPanel — Create Folder</h2>';
    echo '<p>' . htmlspecialchars(
        $message, ENT_QUOTES, 'UTF-8'
    ) . '</p>';
    echo '<p>Return to the PlazaPanel File Manager ';
    echo 'to refresh the folder listing.</p>';
    echo '<p><a href="javascript:history.back()">Go back</a></p>';
    echo '</body></html>';
    exit;
}

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    pp_pilot_finish('POST required.');
}

$user_id = (int)$app->auth->get_user_id();
$type = $_SESSION['s']['user']['typ'] ?? '';

if (!(($user_id === 1 && $type === 'admin') ||
      ($user_id === 2 && $type === 'user'))) {
    pp_pilot_finish('Pilot account is not permitted.');
}

$app->auth->csrf_token_check('POST');

$shell_auth = $app->tform->getAuthSQL('r', 'shell_user');
$web_auth = $app->tform->getAuthSQL('r', 'web_domain');

$record = $app->db->queryOneRecord("
    SELECT shell_user.shell_user_id
    FROM shell_user
    INNER JOIN web_domain
      ON web_domain.domain_id = shell_user.parent_domain_id
    WHERE shell_user.shell_user_id = 2
      AND shell_user.username = 'chidiigwetestingssh'
      AND shell_user.active = 'y'
      AND web_domain.active = 'y'
      AND web_domain.type = 'vhost'
      AND shell_user.server_id = web_domain.server_id
      AND $shell_auth
      AND $web_auth
");

if (!$record) {
    pp_pilot_finish('SSH account not authorized.');
}

$name = $_POST['folder_name'] ?? null;

if (!is_string($name) ||
    !preg_match('/\A[A-Za-z0-9][A-Za-z0-9_-]{0,63}\z/D', $name)) {
    pp_pilot_finish('Invalid folder name.');
}

$socket = @stream_socket_client(
    'unix:///run/plazapanel-shell-create-2.sock',
    $errno,
    $error,
    5
);

if ($socket === false) {
    pp_pilot_finish('Create-folder service unavailable.');
}

stream_set_timeout($socket, 10);

$request = json_encode(array(
    'operation' => 'create_folder',
    'name' => $name
)) . "\n";

$sent = @fwrite($socket, $request);
$raw = $sent === false ? false : @fgets($socket, 4096);
$meta = stream_get_meta_data($socket);
fclose($socket);

$result = (!$meta['timed_out'] && is_string($raw))
    ? json_decode($raw, true) : null;

if (!is_array($result) ||
    ($result['ok'] ?? false) !== true ||
    ($result['name'] ?? null) !== $name) {
    pp_pilot_finish('Folder creation failed or name already exists.');
}

pp_pilot_finish(
    'Folder "' . $name . '" created successfully.',
    true
);
