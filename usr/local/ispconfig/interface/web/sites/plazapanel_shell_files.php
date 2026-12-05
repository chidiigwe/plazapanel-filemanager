<?php
/*
 * PlazaPanel Shell Browser
 * Authorized SSH/SFTP file management.
 * One file root per website, shared with the File Manager.
 * Filesystem actions are restricted by the gateway.
 */

require_once '../../lib/config.inc.php';
require_once '../../lib/app.inc.php';

$app->auth->check_module_permissions('sites');
/*
 * System-wide SSH/SFTP account discovery.
 * Uses ISPConfig record-level authorization.
 */
require_once __DIR__ . '/plazapanel_shell_accounts.inc.php';

$accounts = pp_shell_authorized_accounts($app);

$selected_id = null;

if (isset($_GET['shell_user_id'])) {
    $selected_id = filter_var(
        $_GET['shell_user_id'],
        FILTER_VALIDATE_INT,
        array('options' => array('min_range' => 1))
    );

    if ($selected_id === false) {
        $app->error('Invalid SSH account identifier.');
        exit;
    }
}

/*
 * Resolve the selected account through the shared
 * authorization module.
 */
$selected = null;

if ($selected_id !== null) {
    $selected = pp_shell_resolve_account(
        $app,
        $selected_id
    );

    if ($selected === null) {
        $app->error('SSH account not authorized.');
        exit;
    }
}

function pp_shell_escape($value) {
    return htmlspecialchars(
        (string)$value,
        ENT_QUOTES | ENT_SUBSTITUTE,
        'UTF-8'
    );
}

echo '<div class="page-header">';
echo '<h1>Shell Browser</h1>';
echo '<p class="text-muted">';
echo 'Select an SSH/SFTP account already created in ISPConfig. ';
echo 'Each account opens the same website files as the File Manager.';
echo '</p></div>';

if ($selected !== null) {
    echo '<div class="alert alert-info">';
    echo '<strong>Authorized account: </strong>';
    echo pp_shell_escape($selected['username']);
    echo '<p>Website: ';
    echo pp_shell_escape($selected['domain']);
    echo '</p>';
    echo '<p>Website files: <code>';
    echo pp_shell_escape($selected['document_root']);
    echo '</code> — the same files the File Manager shows for ';
    echo 'this website.</p>';
    echo '</div>';
}

require __DIR__ . '/plazapanel_shell_listing.inc.php';

echo '<div class="panel panel-default">';
echo '<div class="panel-heading"><strong>SSH/SFTP Accounts</strong></div>';
echo '<div class="panel-body">';

if (count($accounts) === 0) {
    echo '<p>No authorized SSH/SFTP accounts were found.</p>';
} else {
    echo '<table class="table table-striped">';
    echo '<thead><tr>';
    echo '<th>Website</th><th>Website Files</th><th>SSH/SFTP Account</th><th>Action</th>';
    echo '</tr></thead><tbody>';

    foreach ($accounts as $account) {
        $id = (int)$account['shell_user_id'];

        $url = 'sites/plazapanel_shell_files.php?shell_user_id=' . $id;

        echo '<tr><td>';
        echo pp_shell_escape($account['domain']);
        echo '</td><td><code>';
        echo pp_shell_escape($account['document_root']);
        echo '</code></td><td>';
        echo pp_shell_escape($account['username']);
        echo '</td><td>';
        echo '<a href="#" class="btn btn-default btn-sm" ';
        echo 'data-load-content="' . pp_shell_escape($url) . '">';
        echo 'Select Account</a>';
        echo '</td></tr>';
    }

    echo '</tbody></table>';
}

echo '</div></div>';
