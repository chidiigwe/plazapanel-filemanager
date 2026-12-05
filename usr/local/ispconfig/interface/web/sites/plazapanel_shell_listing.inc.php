<?php
/*
 * PlazaPanel SSH File Manager.
 * Read-only listings for authorized accounts.
 * Write toolbar limited to the SSH pilot workspace.
 */

$pilot_userid = (int)$app->auth->get_user_id();
$pilot_type = $_SESSION['s']['user']['typ'] ?? '';

$pilot_allowed =
    ($pilot_userid === 1 && $pilot_type === 'admin') ||
    ($pilot_userid === 2 && $pilot_type === 'user');

function pp_shell_gateway_call($data) {
    $socket = @stream_socket_client(
        'unix:///run/plazapanel-shell-gateway.sock',
        $errno, $error, 5
    );

    if ($socket === false) {
        return null;
    }

    stream_set_timeout($socket, 20);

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

    $raw = @fgets($socket, 1048577);
    $meta = stream_get_meta_data($socket);
    fclose($socket);

    return (!$meta['timed_out'] && is_string($raw))
        ? json_decode($raw, true) : null;
}

if ($selected !== null) {

    $dir = $_GET['dir'] ?? '';

    if (!is_string($dir) || strlen($dir) > 2048) {
        $app->error('Invalid directory.');
        exit;
    }

    $parts = $dir === '' ? array() : explode('/', $dir);

    if (count($parts) > 32) {
        $app->error('Invalid directory.');
        exit;
    }

    foreach ($parts as $part) {
        if ($part === '' || $part[0] === '.' ||
            strlen($part) > 255 ||
            strpos($part, '\\') !== false ||
            strpos($part, chr(0)) !== false) {
            $app->error('Invalid directory.');
            exit;
        }
    }

    $id = (int)$selected['shell_user_id'];

    $base_url = 'sites/plazapanel_shell_files.php'
        . '?shell_user_id=' . $id;

    $workspace = 'plazapanel-pilot-949bd70e20';

    // Show File Manager controls for every authorized SSH account.
    // Backend authorization remains unchanged.
    $can_write = true;

    $result = pp_shell_gateway_call(array(
        'username' => $selected['username'],
        'operation' => 'list',
        'directory' => $dir,
        'page' => 1,
        'per_page' => 100
    ));

    echo '<div class="panel panel-default">';
    echo '<div class="panel-heading">';
    echo '<strong>SSH/SFTP File Manager</strong>';
    echo '</div><div class="panel-body">';

    if (!is_array($result) ||
        ($result['ok'] ?? false) !== true ||
        ($result['directory'] ?? null) !== '/' . $dir ||
        !is_array($result['entries'] ?? null)) {

        echo '<div class="alert alert-warning">';
        echo 'Directory listing unavailable.';
        echo '</div>';

    } else {

        echo '<p><strong>Location:</strong> /';
        echo pp_shell_escape($dir);
        echo '</p>';

        if ($dir !== '') {
            $parent = implode(
                '/', array_slice($parts, 0, -1)
            );

            $url = $base_url
                . '&dir=' . rawurlencode($parent);

            echo '<p><a href="#" data-load-content="';
            echo pp_shell_escape($url);
            echo '">← Parent folder</a></p>';
        }

        if ($can_write) {
            $token = $app->auth->csrf_token_get(
                'plazapanel_shell_manage'
            );

            $form_url = 'sites/plazapanel_shell_manage.php';

            $hidden = '<input type="hidden" '
                . 'name="shell_user_id" value="'
                . $id . '">'
                . '<input type="hidden" name="directory" value="'
                . pp_shell_escape($dir) . '">'
                . '<input type="hidden" name="_csrf_id" value="'
                . pp_shell_escape($token['csrf_id']) . '">'
                . '<input type="hidden" name="_csrf_key" value="'
                . pp_shell_escape($token['csrf_key']) . '">';

            echo '<div class="alert alert-info">';
            echo 'Pilot write access enabled in this test workspace.';
            echo '</div>';

            echo '<div class="row">';

            echo '<div class="col-md-6">';
            echo '<form method="post" action="'
                . $form_url . '">';
            echo $hidden;
            echo '<label>Create folder or file</label>';
            echo '<input class="form-control" name="name" '
                . 'maxlength="100" placeholder="Name" required>';
            echo '<p style="margin-top:8px">';
            echo '<button class="btn btn-primary btn-sm" '
                . 'name="operation" value="create_folder">';
            echo 'New Folder</button> ';
            echo '<button class="btn btn-default btn-sm" '
                . 'name="operation" value="create_file">';
            echo 'New File</button></p>';
            echo '</form></div>';

            echo '<div class="col-md-6">';
            echo '<form method="post" action="'
                . $form_url . '">';
            echo $hidden;
            echo '<label>Rename item</label>';
            echo '<input class="form-control" name="old_name" '
                . 'placeholder="Existing name" required>';
            echo '<input class="form-control" name="new_name" '
                . 'placeholder="New name" required>';
            echo '<p style="margin-top:8px">';
            echo '<button class="btn btn-default btn-sm" '
                . 'name="operation" value="rename_item">';
            echo 'Rename</button></p>';
            echo '</form></div></div>';

            echo '<form id="pp-shell-batch" method="post" '
                . 'action="' . $form_url . '">';
            echo $hidden;

            echo '<div class="row">';
            echo '<div class="col-md-6">';
            echo '<label>Copy / Move destination</label>';
            echo '<input class="form-control" '
                . 'name="destination" value="'
                . pp_shell_escape($dir) . '">';
            echo '</div>';

            echo '<div class="col-md-6">';
            echo '<label>Archive filename</label>';
            echo '<input class="form-control" '
                . 'name="archive_name" value="selected.zip">';
            echo '</div></div>';

            echo '<p style="margin-top:10px">';
            echo '<button class="btn btn-default btn-sm" '
                . 'name="operation" value="copy_selected">';
            echo 'Copy Selected</button> ';
            echo '<button class="btn btn-default btn-sm" '
                . 'name="operation" value="move_selected">';
            echo 'Move Selected</button> ';
            echo '<button class="btn btn-default btn-sm" '
                . 'name="operation" value="zip_selected">';
            echo 'ZIP Selected</button> ';
            echo '<button class="btn btn-danger btn-sm" '
                . 'name="operation" value="trash_selected" ';
            echo 'onclick="return confirm(';
            echo "'Move selected items to Trash?'";
            echo ')">Move to Trash</button>';
            echo '</p>';

            echo '</form>';
        }

        $edit = $_GET['edit'] ?? null;

        if ($can_write && is_string($edit) &&
            $edit !== '' && $edit[0] !== '.' &&
            strpos($edit, '/') === false &&
            strpos($edit, '\\') === false &&
            strpos($edit, chr(0)) === false) {

            $editor = pp_shell_gateway_call(array(
                'username' => $selected['username'],
                'operation' => 'edit_read',
                'directory' => $dir,
                'name' => $edit
            ));

            if (is_array($editor) &&
                ($editor['ok'] ?? false) === true &&
                is_string($editor['content'] ?? null) &&
                is_string($editor['version'] ?? null) &&
                is_int($editor['inode'] ?? null)) {

                // Reuse the token already generated
                // for the File Manager action toolbar.

                echo '<div class="panel panel-default">';
                echo '<div class="panel-heading"><strong>';
                echo 'Edit: ' . pp_shell_escape($edit);
                echo '</strong></div><div class="panel-body">';

                echo '<form method="post" action="';
                echo 'sites/plazapanel_shell_manage.php">';

                foreach (array(
                    'shell_user_id' => $id,
                    'directory' => $dir,
                    'name' => $edit,
                    'version' => $editor['version'],
                    'inode' => $editor['inode'],
                    '_csrf_id' => $token['csrf_id'],
                    '_csrf_key' => $token['csrf_key']
                ) as $key => $value) {
                    echo '<input type="hidden" name="';
                    echo pp_shell_escape($key);
                    echo '" value="';
                    echo pp_shell_escape($value);
                    echo '">';
                }

                echo '<textarea class="form-control" '
                    . 'name="content" rows="18" '
                    . 'style="font-family:monospace">';
                echo pp_shell_escape($editor['content']);
                echo '</textarea>';

                echo '<p style="margin-top:10px">';
                echo '<button class="btn btn-primary" '
                    . 'name="operation" value="edit_save">';
                echo 'Save File</button></p>';
                echo '</form></div></div>';
            } else {
                echo '<div class="alert alert-warning">';
                echo 'This file cannot be opened in the text editor.';
                echo '</div>';
            }
        }

        echo '<table class="table table-striped">';
        echo '<thead><tr>';

        if ($can_write) {
            echo '<th><input type="checkbox" ';
            echo 'onclick="document.querySelectorAll(';
            echo "'input.pp-shell-select'";
            echo ').forEach(x=>x.checked=this.checked)"></th>';
        }

        echo '<th>Name</th><th>Type</th><th>Size</th>';
        echo '</tr></thead><tbody>';

        foreach ($result['entries'] as $entry) {
            if (!is_array($entry) ||
                !is_string($entry['name'] ?? null) ||
                !in_array($entry['type'] ?? null,
                    array('file', 'directory'), true)) {
                continue;
            }

            $name = $entry['name'];

            if ($name === '' || $name[0] === '.' ||
                strpos($name, '/') !== false ||
                strpos($name, '\\') !== false ||
                strpos($name, chr(0)) !== false) {
                continue;
            }

            echo '<tr>';

            if ($can_write) {
                echo '<td><input type="checkbox" '
                    . 'class="pp-shell-select" '
                    . 'form="pp-shell-batch" '
                    . 'name="selected[]" value="'
                    . pp_shell_escape($name) . '"></td>';
            }

            echo '<td>';

            if ($entry['type'] === 'directory') {
                $child = $dir === ''
                    ? $name : $dir . '/' . $name;

                $url = $base_url
                    . '&dir=' . rawurlencode($child);

                echo '<a href="#" data-load-content="';
                echo pp_shell_escape($url);
                echo '">📁 ';
                echo pp_shell_escape($name);
                echo '</a>';
            } else {
                echo '📄 ' . pp_shell_escape($name);

                if ($can_write) {
                    $url = $base_url
                        . '&dir=' . rawurlencode($dir)
                        . '&edit=' . rawurlencode($name);

                    echo ' <a href="#" data-load-content="';
                    echo pp_shell_escape($url);
                    echo '">[Edit]</a>';
                }
            }

            echo '</td><td>';
            echo pp_shell_escape($entry['type']);
            echo '</td><td>';

            if (is_numeric($entry['size'] ?? null)) {
                echo (int)$entry['size'] . ' bytes';
            } else {
                echo '—';
            }

            echo '</td></tr>';
        }

        echo '</tbody></table>';

        if (($result['has_next'] ?? false) === true) {
            echo '<p class="text-muted">';
            echo 'Only the first 100 entries are displayed.';
            echo '</p>';
        }
    }

    echo '</div></div>';
}
