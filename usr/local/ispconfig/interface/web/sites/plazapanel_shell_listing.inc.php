<?php
/*
 * PlazaPanel Shell Browser.
 *
 * One file root per website, shared with the File Manager:
 * the website root (/var/www/clients/clientN/webN). The
 * gateway resolves the selected SSH/SFTP account to that
 * root, so this page lists the same files the File Manager
 * shows for the same website, and changes made here appear
 * there (and the other way around).
 *
 * Authorization is ISPConfig record-level authorization for
 * the selected account (see plazapanel_shell_accounts.inc.php);
 * every operation is validated again by the gateway and by
 * the filesystem worker. Uploads and extractions use the
 * per-website upload/extract sockets, rooted at web/ and
 * django/, exactly as the File Manager uses them.
 *
 * The bare directory name 'home' is the website root itself,
 * as in the File Manager: the real home/ directory cannot be
 * listed (it is traverse-only), so home/<account> stays out
 * of reach until that is decided separately.
 */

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

    // 'home' is the website root itself, as in the File Manager.
    if ($dir === 'home') {
        $dir = '';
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

    $site_root = (string)($selected['document_root'] ?? '');
    $domain_id = (int)($selected['parent_domain_id'] ?? 0);

    $filemanager_url = $domain_id > 0
        ? 'sites/plazapanel_filemanager.php?domain_id='
            . $domain_id
            . ($dir !== '' ? '&dir=' . rawurlencode($dir) : '')
        : 'sites/plazapanel_filemanager.php';

    // The File Manager controls are offered for every authorized
    // SSH/SFTP account. Backend authorization is unchanged.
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
    echo '<strong>Shell Browser</strong>';
    echo '</div><div class="panel-body">';

    echo '<div class="alert alert-info">';
    echo 'Same files as the File Manager. Website files: <code>';
    echo pp_shell_escape($site_root);
    echo '</code> — changes here appear in the File Manager, ';
    echo 'and the other way around. ';
    echo '<a href="#" data-load-content="';
    echo pp_shell_escape($filemanager_url);
    echo '">Open in File Manager</a>';
    echo '</div>';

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
            echo 'Create, edit, upload, zip and extract work here ';
            echo 'on the same website files as the File Manager. ';
            echo 'Uploads and extractions are available inside ';
            echo 'web/ or django/.';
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

            echo '<div class="row" style="margin-top:12px">';

            echo '<div class="col-md-6">';
            echo '<form method="post" action="'
                . $form_url . '" enctype="multipart/form-data">';
            echo $hidden;
            echo '<label>Upload file</label>';
            echo '<input type="file" name="pp_upload" required>';
            echo '<p style="margin-top:8px">';
            echo '<button class="btn btn-primary btn-sm" '
                . 'name="operation" value="upload_file">';
            echo 'Upload</button></p>';
            echo '<p class="text-muted">Uploads are available '
                . 'inside web/ or django/. Executable files '
                . '(.php, and scripts inside web/) are refused.</p>';
            echo '</form></div>';

            echo '<div class="col-md-6">';
            echo '<form method="post" action="'
                . $form_url . '">';
            echo $hidden;
            echo '<label>Extract ZIP archive</label>';
            echo '<input class="form-control" '
                . 'name="archive_name" '
                . 'placeholder="archive.zip" required>';
            echo '<input class="form-control" '
                . 'name="destination_name" '
                . 'placeholder="New folder name" required>';
            echo '<p style="margin-top:8px">';
            echo '<button class="btn btn-success btn-sm" '
                . 'name="operation" value="extract_zip">';
            echo 'Extract</button></p>';
            echo '<p class="text-muted">Extraction is available '
                . 'inside web/ or django/.</p>';
            echo '</form></div></div>';

            $trash_url = $base_url
                . ($dir !== ''
                    ? '&dir=' . rawurlencode($dir) : '')
                . '&trash=1';

            echo '<p style="margin-top:12px">';
            echo '<a href="#" data-load-content="';
            echo pp_shell_escape($trash_url);
            echo '">View Trash</a></p>';

            if (($_GET['trash'] ?? '') === '1') {
                $trash = pp_shell_gateway_call(array(
                    'username' => $selected['username'],
                    'operation' => 'trash_list',
                    'directory' => ''
                ));

                echo '<div class="panel panel-default">';
                echo '<div class="panel-heading"><strong>';
                echo 'Trash</strong></div><div class="panel-body">';

                if (!is_array($trash) ||
                    ($trash['ok'] ?? false) !== true ||
                    !is_array($trash['items'] ?? null)) {
                    echo '<p>Trash is unavailable.</p>';
                } elseif (count($trash['items']) === 0) {
                    echo '<p>Trash is empty.</p>';
                } else {
                    echo '<table class="table table-striped">';
                    echo '<thead><tr><th>Name</th>'
                        . '<th>Was in</th><th>Deleted</th>'
                        . '<th>Actions</th></tr></thead><tbody>';

                    foreach ($trash['items'] as $item) {
                        if (!is_array($item) ||
                            !is_string($item['id'] ?? null) ||
                            !is_string($item['name'] ?? null)) {
                            continue;
                        }

                        $item_id = $item['id'];

                        echo '<tr><td>';
                        echo pp_shell_escape($item['name']);
                        echo '</td><td>';
                        echo pp_shell_escape(
                            $item['directory'] ?? ''
                        );
                        echo '</td><td>';
                        echo pp_shell_escape(
                            $item['deleted_at'] ?? ''
                        );
                        echo '</td><td>';

                        echo '<form method="post" action="'
                            . $form_url . '" '
                            . 'style="display:inline">';
                        echo $hidden;
                        echo '<input type="hidden" '
                            . 'name="item_id" value="'
                            . pp_shell_escape($item_id) . '">';
                        echo '<button class="btn btn-default '
                            . 'btn-sm" name="operation" '
                            . 'value="trash_restore">'
                            . 'Restore</button></form> ';

                        echo '<form method="post" action="'
                            . $form_url . '" '
                            . 'style="display:inline" '
                            . 'onsubmit="return confirm('
                            . "'Delete this item permanently?'"
                            . ')">';
                        echo $hidden;
                        echo '<input type="hidden" '
                            . 'name="item_ids[]" value="'
                            . pp_shell_escape($item_id) . '">';
                        echo '<button class="btn btn-danger '
                            . 'btn-sm" name="operation" '
                            . 'value="trash_purge_files">'
                            . 'Delete forever</button></form>';

                        echo '</td></tr>';
                    }

                    echo '</tbody></table>';
                }

                echo '</div></div>';
            }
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

            // Dotfiles are shown, as in the File Manager
            // (a .htaccess created there must be visible here).
            // Dot-directories stay hidden: neither surface lets
            // a directory path start with '.', so they cannot
            // be entered (.ssh included).
            if ($name === '' || $name === '.' || $name === '..' ||
                ($entry['type'] === 'directory'
                    && $name[0] === '.') ||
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

                    $download_url =
                        'sites/plazapanel_shell_manage.php'
                        . '?shell_user_id=' . $id
                        . '&directory=' . rawurlencode($dir)
                        . '&download=' . rawurlencode($name);

                    echo ' <a href="';
                    echo pp_shell_escape($download_url);
                    echo '">[Download]</a>';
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
