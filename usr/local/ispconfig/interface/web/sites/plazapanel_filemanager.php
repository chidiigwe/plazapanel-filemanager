<?php
/*
 * PlazaPanel File Manager
 * Version 0.9.37
 *
 * Authorized website selector only.
 * No filesystem operations.
 */

require_once '../../lib/config.inc.php';
require_once '../../lib/app.inc.php';

// The local ISPConfig server id (interface config). File Manager
// sockets live on this server only, so a website hosted elsewhere
// is never browsed from here. Falls back to 0 (no website matches)
// when the config value is absent, failing closed.
$plazapanel_server_id = (int)($conf['server_id'] ?? 0);

$app->auth->check_module_permissions('sites');

$app->uses('tpl,tform');
$app->tpl->newTemplate('templates/plazapanel_filemanager.htm');
$app->tpl_defaults();

$auth_sql = $app->tform->getAuthSQL('u', 'web_domain');

$sql = "
    SELECT
        web_domain.domain_id,
        web_domain.domain,
        web_domain.server_id
    FROM web_domain
    WHERE web_domain.type = 'vhost'
      AND web_domain.parent_domain_id = 0
      AND web_domain.active = 'y'
      AND $auth_sql
    ORDER BY web_domain.domain
";

$records = $app->db->queryAllRecords($sql);

$websites = array();

if (is_array($records)) {
    foreach ($records as $record) {
        $websites[] = array(
            'domain_id' => (int)$record['domain_id'],
            'domain' => htmlspecialchars(
                $record['domain'],
                ENT_QUOTES,
                'UTF-8'
            ),
            'server_id' => (int)$record['server_id'],
            'open_url' => 'sites/plazapanel_filemanager.php?domain_id=' . (int)$record['domain_id']
        );
    }
}

$app->tpl->setloop('websites', $websites);
$app->tpl->setVar(
    'has_websites',
    count($websites) > 0 ? 1 : 0
);


$app->tpl->setVar('show_selected_site', 0);

if (isset($_GET['domain_id'])) {
    $selected_id = filter_var(
        $_GET['domain_id'],
        FILTER_VALIDATE_INT,
        array('options' => array('min_range' => 1))
    );

    if ($selected_id === false) {
        $app->error('Invalid website identifier.');
    }

    $selected_site = $app->db->queryOneRecord(
        "SELECT domain_id, domain, server_id, system_user, plazapanel_django_enabled
         FROM web_domain
         WHERE domain_id = ?
           AND type = 'vhost'
           AND parent_domain_id = 0
           AND $auth_sql
           AND active = 'y'
         ",
        $selected_id
    );

    if (!$selected_site) {
        $app->error('Website not authorized.');
    }


    // PlazaPanel development pilot: rely on the existing ISPConfig
    // module and record-level authorization checks above.
    // Production requires independent IPC tenant authorization.

    // PlazaPanel: restricted development pilot.
    // This is an application-level allowlist, not independent
    // authentication for the underlying Unix socket services.
    // Website update permission is required for File Manager access.
    // The selected active website is authorized by ISPConfig above.

// Shown in the File Manager itself when a requested folder cannot
    // be opened, instead of ending the page with a bare error.
    // A trailing slash is navigation noise, not a different folder.
    $directory_notice = '';

    $current_directory = isset($_GET['dir']) && is_string($_GET['dir'])
        ? rtrim($_GET['dir'], '/') : 'home';

    if (!is_string($current_directory) ||
        strlen($current_directory) > 2048) {
        $app->error('Invalid directory.');
        exit;
    }

    if ($current_directory === '') {
        $current_directory = 'home';
    }

    // Folder links are built as 'home/<name>' (Website Home is
    // 'home'), so strip a single leading 'home/' before validation:
    // home/django means the django/ folder at the site root. The
    // safety checks below still run on what remains: home/.ssh
    // becomes '.ssh' (rejected). The one exception is the real
    // home/ folder itself: home/home (and home/home/<shelluser>)
    // is NOT stripped, so it keeps addressing the site's own
    // home/ directory instead of collapsing to the site root.
    if (strpos($current_directory, 'home/') === 0) {
        $remainder = substr($current_directory, 5);
        if (
            $remainder !== 'home' &&
            strpos($remainder, 'home/') !== 0
        ) {
            $current_directory = $remainder;
            if ($current_directory === '') {
                $current_directory = 'home';
            }
        }
    }

    $parts = explode('/', $current_directory);
    // The file socket is rooted at the site root now, so any
    // non-hidden top-level directory of the site may be browsed;
    // 'web' and 'django' keep their existing socket routing below.
    // 'home' on its own is the site root itself. The real home/
    // folder is browsable too, as home/home[/<shelluser>] -- the
    // socket enforces that only the site's own shell-user homes
    // can be entered. Hidden folders (any segment starting with
    // '.') stay unbrowsable: the listing never links to them, and
    // a direct or stale link falls back to Website Home with an
    // explanation instead of a dead error page.
    $valid_path = (
        $current_directory === 'home' ||
        (
            count($parts) <= 32 &&
            $parts[0] !== '' &&
            $parts[0] !== 'home' &&
            $parts[0][0] !== '.'
        ) ||
        (
            count($parts) >= 2 &&
            $parts[0] === 'home' &&
            $parts[1] === 'home'
        )
    );

    foreach ($parts as $part) {
        if (
            $part === '' || $part === '.' || $part === '..' ||
            ($part !== '' && $part[0] === '.') ||
            strlen($part) > 255 ||
            strpos($part, chr(0)) !== false ||
            strpos($part, chr(92)) !== false
        ) {
            $valid_path = false;
        }
    }

    if (!$valid_path) {
        $directory_notice = 'That folder cannot be opened in File '
            . 'Manager. Hidden and system folders are not browsable; '
            . 'deleted files are recovered through Trash.';
        $current_directory = 'home';
        $parts = array('home');
    }

    $page = isset($_GET['page']) ? filter_var(
        $_GET['page'], FILTER_VALIDATE_INT,
        array('options' => array('min_range' => 1, 'max_range' => 10000))
    ) : 1;

    if ($page === false) {
        $app->error('Invalid page number.');
        exit;
    }

    // PlazaPanel: validated page-size selection.
    $per_page = 50;

    if (isset($_GET['per_page'])) {
        if (
            !is_string($_GET['per_page']) ||
            !in_array($_GET['per_page'], array('25', '50', '100'), true)
        ) {
            $app->error('Invalid page size.');
            exit;
        }

        $per_page = (int)$_GET['per_page'];
    }
    $file_entries = array();
    $listing_available = 0;
    $has_previous = 0;
    $has_next = 0;
    $total_pages = 1;
    $total_entries = 0;
    $listing_error = '';
    $hidden_system_entries = 0;

    // PlazaPanel: resolve the website socket from ISPConfig.
    // The selected website must already have passed getAuthSQL().
    // This does not replace independent IPC authorization.

    $website_id = (int)$selected_site['domain_id'];
    $system_user = (string)$selected_site['system_user'];

    $django_socket_path =
        '/run/plazapanel-django-' . $system_user . '.sock';

    $django_available =
        (int)$selected_site['server_id'] === $plazapanel_server_id
        && $plazapanel_server_id !== 0
        && preg_match('/\\Aweb[0-9]+\\z/D', $system_user)
        && file_exists($django_socket_path);

    $is_django_directory =
        $current_directory === 'django'
        || strpos($current_directory, 'django/') === 0;

    if (
        $is_django_directory &&
        (
            $selected_site['plazapanel_django_enabled'] !== 'y' ||
            !$django_available
        )
    ) {
        $app->error('Django hosting is not enabled for this website.');
        exit;
    }

    $app->tpl->setVar(
        'plazapanel_is_django',
        $is_django_directory ? 1 : 0
    );

    // 'home' is the site root itself and lists via the file socket.
    if (true) {
        if (
            (int)$selected_site['server_id'] !== $plazapanel_server_id ||
            $plazapanel_server_id === 0 ||
            !preg_match('/\\Aweb[0-9]+\\z/D', $system_user)
        ) {
            $app->error('Live browsing is not configured for this website.');
            exit;
        }

        if ($is_django_directory) {
            $site_socket_path = $django_socket_path;
            $relative_path = $current_directory === 'django'
                ? '' : substr($current_directory, 7);
        } else {
            $site_socket_path =
                '/run/plazapanel-file-' . $system_user . '.sock';
            // The file socket is rooted at the site root, so the
            // virtual directory maps to itself; 'home' is the root.
            // The real home/ folder is addressed as 'home/home'
            // in the URL, so strip that one prefix for the socket:
            // 'home/home' -> 'home', 'home/home/<shelluser>' ->
            // 'home/<shelluser>'.
            if ($current_directory === 'home') {
                $relative_path = '';
            } elseif (
                $current_directory === 'home/home' ||
                strpos($current_directory, 'home/home/') === 0
            ) {
                $relative_path = substr($current_directory, 5);
            } else {
                $relative_path = $current_directory;
            }
        }

        // Upload and extraction routing. django/ uses the Django
        // sockets with the django-relative directory, web/ uses the
        // public-web sockets with the web-relative directory, and
        // every other directory of the site root -- including
        // Website Home itself -- uses the site-root sockets with
        // the site-root-relative directory. The site-root workers
        // enforce the path-aware executable policy: .php refused
        // everywhere, other scripts refused inside web/ only.
        $web_relative_path = $relative_path;
        if (!$is_django_directory) {
            if ($current_directory === 'web') {
                $web_relative_path = '';
            } elseif (strpos($current_directory, 'web/') === 0) {
                $web_relative_path = substr($current_directory, 4);
            } else {
                $web_relative_path = null;
            }
        }

        if ($is_django_directory) {
            $transfer_socket =
                'unix:///run/plazapanel-django-upload-' .
                $system_user . '.sock';
            $transfer_directory = $relative_path;
            $transfer_extract_socket =
                '/run/plazapanel-django-extract-' .
                $system_user . '.sock';
            $transfer_extract_directory = $relative_path;
        } elseif ($web_relative_path !== null) {
            $transfer_socket =
                'unix:///run/plazapanel-upload-' .
                $system_user . '.sock';
            $transfer_directory = $web_relative_path;
            $transfer_extract_socket =
                '/run/plazapanel-extract-' .
                $system_user . '.sock';
            $transfer_extract_directory = $web_relative_path;
        } else {
            $transfer_socket =
                'unix:///run/plazapanel-root-upload-' .
                $system_user . '.sock';
            $transfer_directory = $relative_path;
            $transfer_extract_socket =
                '/run/plazapanel-root-extract-' .
                $system_user . '.sock';
            $transfer_extract_directory = $relative_path;
        }

        // Issue a new single-use CSRF token for authenticated actions.

        // Read-only destination folder browser.
        if (
            $_SERVER['REQUEST_METHOD'] === 'GET' &&
            ($_GET['pp_folder_list'] ?? '') === '1'
        ) {
            $page_number = filter_var(
                $_GET['folder_page'] ?? '1',
                FILTER_VALIDATE_INT,
                array('options' => array(
                    'min_range' => 1,
                    'max_range' => 100
                ))
            );

            $result = array(
                'ok' => false,
                'error' => 'Folder listing unavailable.'
            );
            $status = 400;

            if ($page_number !== false) {
                $connection = @stream_socket_client(
                    'unix://' . $site_socket_path,
                    $errno,
                    $errstr,
                    5
                );

                if ($connection !== false) {
                    stream_set_timeout($connection, 15);

                    $request = json_encode(array(
                        'operation' => 'list_folders',
                        'directory' => $relative_path,
                        'page' => $page_number
                    )) . "\n";

                    $sent = 0;
                    $length = strlen($request);

                    while ($sent < $length) {
                        $written = @fwrite(
                            $connection, substr($request, $sent)
                        );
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

                    $decoded = (
                        !$meta['timed_out'] && is_string($raw)
                    ) ? json_decode($raw, true) : null;

                    if (
                        is_array($decoded) &&
                        is_bool($decoded['ok'] ?? null)
                    ) {
                        $result = $decoded;
                        $status = $decoded['ok'] ? 200 : 400;
                    } else {
                        $status = 503;
                    }
                } else {
                    $status = 503;
                }
            }

            while (ob_get_level() > 0) {
                ob_end_clean();
            }

            http_response_code($status);
            header('Content-Type: application/json; charset=utf-8');
            header('Cache-Control: private, no-store');
            header('X-Content-Type-Options: nosniff');
            echo json_encode($result);
            exit;
        }

        // Website permissions have already been checked above.
        if (
            $_SERVER['REQUEST_METHOD'] === 'GET' &&
            ($_GET['pp_csrf_refresh'] ?? '') === '1'
        ) {
            $token = $app->auth->csrf_token_get(
                'plazapanel_filemanager'
            );

            while (ob_get_level() > 0) {
                ob_end_clean();
            }

            header('Content-Type: application/json; charset=utf-8');
            header('Cache-Control: private, no-store');
            header('X-Content-Type-Options: nosniff');

            echo json_encode(array(
                'ok' => true,
                'csrf_id' => $token['csrf_id'],
                'csrf_key' => $token['csrf_key']
            ));
            exit;
        }

        // PlazaPanel: Django hosting approval for this website.
        // Moved here from the removed Django Hosting page: the
        // toggle lives in the File Manager now. It flips the same
        // web_domain.plazapanel_django_enabled column the old page
        // wrote; provisioning follows through the reconcile timer,
        // which rebuilds the registry and syncs the Django socket
        // units. Administrators only; the website must already
        // have passed getAuthSQL() and live on this server.
        if (
            $_SERVER['REQUEST_METHOD'] === 'POST' &&
            ($_POST['pp_action'] ?? '') === 'django_toggle'
        ) {
            if (!$app->auth->is_admin()) {
                http_response_code(403);
                header('Content-Type: application/json');
                echo json_encode(array(
                    'ok' => false,
                    'error' => 'Administrator permission required.'
                ));
                exit;
            }

            $app->auth->csrf_token_check('POST');

            $value = $_POST['django_enabled'] ?? null;

            if (
                (int)$selected_site['server_id'] !== $plazapanel_server_id ||
                $plazapanel_server_id === 0 ||
                !in_array($value, array('y', 'n'), true)
            ) {
                http_response_code(400);
                header('Content-Type: application/json');
                echo json_encode(array(
                    'ok' => false,
                    'error' => 'Invalid Django approval request.'
                ));
                exit;
            }

            $app->db->query(
                "UPDATE web_domain
                 SET plazapanel_django_enabled = ?
                 WHERE domain_id = ?
                   AND type = 'vhost'
                   AND parent_domain_id = 0
                   AND active = 'y'",
                $value,
                $selected_id
            );

            while (ob_get_level() > 0) {
                ob_end_clean();
            }

            header('Content-Type: application/json; charset=utf-8');
            header('Cache-Control: no-store');
            header('X-Content-Type-Options: nosniff');

            echo json_encode(array(
                'ok' => true,
                'approved' => $value === 'y',
                'message' => $value === 'y'
                    ? 'Approved. Server provisioning is pending.'
                    : 'Approval revoked. Service reconciliation is pending.'
            ));
            exit;
        }

        // Folder upload: the directory part of a file's
        // webkitRelativePath, relative to the current folder.
        // Mirrors upload_policy.py (upload_policy is authoritative;
        // this pre-check only refuses early so a refused file does
        // not leave empty folders behind).
        // BEGIN plazapanel_upload_helpers
        function plazapanel_validate_relative_path($relative_path) {
            // Returns the directory components, or false when invalid.
            // '' means the file goes directly into the current folder.
            if (!is_string($relative_path)) {
                return false;
            }
            if ($relative_path === '') {
                return array();
            }
            if (
                strlen($relative_path) > 2048 ||
                $relative_path[0] === '/' ||
                substr($relative_path, -1) === '/'
            ) {
                return false;
            }
            $parts = explode('/', $relative_path);
            foreach ($parts as $part) {
                if (
                    $part === '' || $part === '.' || $part === '..' ||
                    strlen($part) > 255 ||
                    preg_match('~[\\\\/\x00-\x1f\x7f]~', $part)
                ) {
                    return false;
                }
            }
            return $parts;
        }

        function plazapanel_blocked_upload_extension($name, $public_web) {
            // Mirror of upload_policy.blocked_extension: PHP-family
            // extensions are blocked everywhere; other script
            // extensions only inside the public web docroot.
            $lower = strtolower($name);
            if (strpos($lower, '.') === false) {
                return null;
            }
            if ($lower[0] === '.' && substr_count($lower, '.') === 1) {
                $ext = $lower;
            } else {
                $ext = '.' . substr($lower, strrpos($lower, '.') + 1);
            }
            $always = array(
                '.php', '.php3', '.php4', '.php5', '.php7', '.php8',
                '.phtml', '.phar'
            );
            if (in_array($ext, $always, true)) {
                return $ext;
            }
            if ($public_web) {
                $web = array('.cgi', '.pl', '.sh');
                if (in_array($ext, $web, true)) {
                    return $ext;
                }
            }
            return null;
        }

        function plazapanel_socket_json($socket_path, $payload, $timeout) {
            // One JSON request + one JSON reply over a Unix socket.
            // Returns the decoded reply array, or null on failure.
            $conn = @stream_socket_client(
                'unix://' . $socket_path, $errno, $errstr, 5
            );
            if ($conn === false || $payload === false) {
                if (is_resource($conn)) {
                    fclose($conn);
                }
                return null;
            }
            stream_set_timeout($conn, $timeout);
            $payload .= "\n";
            $offset = 0;
            while ($offset < strlen($payload)) {
                $n = @fwrite($conn, substr($payload, $offset));
                if ($n === false || $n === 0) {
                    break;
                }
                $offset += $n;
            }
            $raw = $offset === strlen($payload)
                ? @fgets($conn, 16384) : false;
            $meta = stream_get_meta_data($conn);
            fclose($conn);
            if ($meta['timed_out'] || !is_string($raw)) {
                return null;
            }
            $decoded = json_decode($raw, true);
            return is_array($decoded) ? $decoded : null;
        }

        function plazapanel_ensure_subfolders(
            $site_socket_path, $base_directory, $parts
        ) {
            // Creates each component of $parts under $base_directory
            // through the file socket, treating "already exists" as
            // success. Returns true, or an error string.
            $current = $base_directory;
            foreach ($parts as $part) {
                $reply = plazapanel_socket_json(
                    $site_socket_path,
                    json_encode(array(
                        'operation' => 'create_folder',
                        'directory' => $current,
                        'name' => $part
                    )),
                    30
                );
                if (!is_array($reply) || !is_bool($reply['ok'] ?? null)) {
                    return 'Folder creation was not confirmed.';
                }
                if ($reply['ok'] !== true) {
                    $error = $reply['error'] ?? '';
                    if ($error !==
                        'A file or folder with this name already exists.'
                    ) {
                        return $error !== ''
                            ? $error : 'Folder creation failed.';
                    }
                    // Already exists: the upload worker refuses the
                    // target when it is not a directory, so a file
                    // of that name fails safely below.
                }
                $current = $current === ''
                    ? $part : $current . '/' . $part;
            }
            return true;
        }
        // END plazapanel_upload_helpers

        // Development pilot: per-website streaming file uploads.
        // This code is reached after normal site authorization.
        if (
            $_SERVER['REQUEST_METHOD'] === 'POST' &&
            ($_POST['pp_action'] ?? '') === 'upload_file'
        ) {
            $app->auth->csrf_token_check('POST');

            $result = array(
                'ok' => false,
                'error' => 'Upload failed.'
            );
            $status = 400;

            // Routing (django / web / site root) was resolved
            // above into $transfer_socket / $transfer_directory.
            $upload_socket = $transfer_socket;

            if (
                (int)$selected_site['server_id'] !== $plazapanel_server_id ||
                $plazapanel_server_id === 0 ||
                !preg_match('/\Aweb[1-9][0-9]*\z/D', $system_user)
            ) {
                $status = 403;
                $result['error'] = 'Invalid website upload identity.';
            } elseif (
                !isset($_FILES['pp_upload']) ||
                !is_array($_FILES['pp_upload']) ||
                is_array($_FILES['pp_upload']['name'] ?? null)
            ) {
                $result['error'] = 'No valid upload was received.';
            } else {
                $file = $_FILES['pp_upload'];

                if (($file['error'] ?? UPLOAD_ERR_NO_FILE) !== UPLOAD_ERR_OK) {
                    $result['error'] =
                        'PHP rejected the upload. Code: ' .
                        (int)($file['error'] ?? UPLOAD_ERR_NO_FILE);
                } else {
                    $name = $file['name'] ?? null;
                    $size = $file['size'] ?? null;
                    $temp = $file['tmp_name'] ?? null;

                    $valid = is_string($name) &&
                        $name !== '' &&
                        $name !== '.' &&
                        $name !== '..' &&
                        strlen($name) <= 255 &&
                        !preg_match('~[\\\\/\x00-\x1f\x7f]~', $name) &&
                        is_int($size) &&
                        $size >= 0 &&
                        $size <= 500 * 1024 * 1024 &&
                        is_string($temp) &&
                        is_uploaded_file($temp);

                    $sub_parts = null;
                    $target_directory = $transfer_directory;

                    if (!$valid) {
                        $result['error'] =
                            'Invalid filename or file exceeds 500 MB.';
                    } else {
                        // Folder upload: the file's folder-relative
                        // directory (webkitRelativePath minus the file
                        // name). Each component is validated, the
                        // subfolders are created through the file
                        // socket, and the upload goes to the combined
                        // target directory -- so the policy is enforced
                        // by the worker on the real target directory.
                        $sub_parts = plazapanel_validate_relative_path(
                            $_POST['pp_relative_path'] ?? ''
                        );
                        if ($sub_parts === false) {
                            $result['error'] =
                                'Invalid upload folder path.';
                            $sub_parts = null;
                        }

                        if ($sub_parts !== null) {
                            $target_directory = $transfer_directory;
                            foreach ($sub_parts as $part) {
                                $target_directory = $target_directory === ''
                                    ? $part
                                    : $target_directory . '/' . $part;
                            }

                            // PHP-side mirror of the upload policy, so
                            // a refused file is reported before any
                            // folder is created. The worker re-checks
                            // and is authoritative. Django workspaces
                            // are never public web; the web socket is
                            // rooted at web/ so every target is public
                            // web; the root socket's target is
                            // site-root-relative, so only a target at
                            // web/ or under it is public web.
                            if ($is_django_directory) {
                                $target_public_web = false;
                            } elseif ($web_relative_path !== null) {
                                $target_public_web = true;
                            } else {
                                $target_public_web =
                                    $target_directory === 'web' ||
                                    strpos(
                                        $target_directory, 'web/'
                                    ) === 0;
                            }
                            $blocked = plazapanel_blocked_upload_extension(
                                $name, $target_public_web
                            );
                            if ($blocked !== null) {
                                $result['error'] =
                                    'Executable file type \'' . $blocked .
                                    '\' is not allowed' .
                                    ($target_public_web
                                        ? ' in the public web directory.'
                                        : '.');
                                $sub_parts = null;
                            }
                        }

                        if ($sub_parts !== null && count($sub_parts) > 0) {
                            $ensured = plazapanel_ensure_subfolders(
                                $site_socket_path,
                                $relative_path,
                                $sub_parts
                            );
                            if ($ensured !== true) {
                                $result['error'] = $ensured;
                                $sub_parts = null;
                            }
                        }
                    }

                    if ($sub_parts !== null && $valid) {
                        $checksum = hash_file('sha256', $temp);
                        $length = filesize($temp);
                        $source = @fopen($temp, 'rb');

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

                            $status = 503;
                            $result['error'] =
                                'Upload service unavailable or invalid input.';
                        } else {
                            stream_set_timeout($conn, 900);

                            $header = json_encode(array(
                                'directory' => $target_directory,
                                'filename' => $name,
                                'size' => $size,
                                'sha256' => $checksum
                            ));

                            $header_ok = is_string($header) &&
                                strlen($header) <= 4096;

                            $sent_header = $header_ok
                                ? @fwrite($conn, $header . "\n")
                                : false;

                            $expected_header = $header_ok
                                ? strlen($header) + 1
                                : 0;

                            $copied = $sent_header === $expected_header
                                ? @stream_copy_to_stream(
                                    $source,
                                    $conn,
                                    $size
                                )
                                : false;

                            fclose($source);

                            if ($copied === $size) {
                                $raw = @fgets($conn, 16384);
                                $meta = stream_get_meta_data($conn);

                                if (
                                    !$meta['timed_out'] &&
                                    is_string($raw)
                                ) {
                                    $reply = json_decode($raw, true);
                                    if (
                                        is_array($reply) &&
                                        is_bool($reply['ok'] ?? null)
                                    ) {
                                        $result = $reply;
                                        $status = $reply['ok'] ? 200 : 409;
                                    }
                                }
                            }

                            fclose($conn);
                        }
                    }
                }
            }

            $next_csrf = $app->auth->csrf_token_get(
                'plazapanel_filemanager'
            );

            $result['csrf_id'] = $next_csrf['csrf_id'];
            $result['csrf_key'] = $next_csrf['csrf_key'];

            while (ob_get_level() > 0) {
                ob_end_clean();
            }

            http_response_code($status);
            header('Content-Type: application/json; charset=utf-8');
            header('Cache-Control: private, no-store');
            header('X-Content-Type-Options: nosniff');

            echo json_encode($result);
            exit;
        }


        // PlazaPanel: extract one ZIP at the private Django root.
        if (
            $_SERVER['REQUEST_METHOD'] === 'POST' &&
            ($_POST['pp_action'] ?? '') === 'extract_zip'
        ) {
            $app->auth->csrf_token_check('POST');

            $result = array(
                'ok' => false,
                'error' => 'Extraction rejected.'
            );
            $status = 400;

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

            // Routing (django / web / site root) was resolved
            // above into $transfer_extract_socket /
            // $transfer_extract_directory.
            $extract_path = $transfer_extract_socket;

            if (
                !is_string($transfer_extract_directory) ||
                strlen($transfer_extract_directory) > 2048
            ) {
                $result['error'] =
                    'Extraction is unavailable in this folder.';

            } elseif (!$valid_archive || !$valid_destination) {
                $result['error'] =
                    'Select one ZIP and enter a valid new folder name.';

            } else {
                $request = json_encode(array(
                    'archive' => $archive,
                    'destination' => $destination,
                    'directory' => $transfer_extract_directory
                ));

                $conn = @stream_socket_client(
                    'unix://' . $extract_path,
                    $errno,
                    $errstr,
                    5
                );

                if ($conn === false) {
                    $status = 503;
                    $result['error'] =
                        'ZIP extraction service is unavailable.';
                } else {
                    stream_set_timeout($conn, 900);

                    $expected = strlen($request) + 1;
                    $written = @fwrite($conn, $request . "\n");

                    $raw = $written === $expected
                        ? @fgets($conn, 8192)
                        : false;

                    $meta = stream_get_meta_data($conn);
                    fclose($conn);

                    $reply = (
                        !$meta['timed_out'] &&
                        is_string($raw)
                    ) ? json_decode($raw, true) : null;

                    if (
                        is_array($reply) &&
                        ($reply['ok'] ?? false) === true &&
                        ($reply['destination'] ?? null) === $destination
                    ) {
                        $result = array(
                            'ok' => true,
                            'destination' => $destination,
                            'message' => 'ZIP extracted successfully.'
                        );
                        $status = 200;
                    } else {
                        $status = 409;
                        $result['error'] =
                            is_array($reply) &&
                            is_string($reply['error'] ?? null)
                            ? $reply['error']
                            : 'ZIP extraction failed or timed out.';
                    }
                }
            }

            while (ob_get_level() > 0) {
                ob_end_clean();
            }

            http_response_code($status);
            header('Content-Type: application/json; charset=utf-8');
            header('Cache-Control: private, no-store');
            header('X-Content-Type-Options: nosniff');

            echo json_encode($result);
            exit;
        }


        // PlazaPanel: Copy and Move selected items.
        if (
            $_SERVER['REQUEST_METHOD'] === 'POST' &&
            in_array(
                $_POST['pp_action'] ?? '',
                array('copy_selected', 'move_selected'),
                true
            )
        ) {
            $app->auth->csrf_token_check('POST');

            $operation = $_POST['pp_action'];
            $names = $_POST['selected'] ?? null;
            $destination = $_POST['destination_directory'] ?? null;

            $valid = is_array($names) &&
                count($names) >= 1 &&
                count($names) <= 50 &&
                is_string($destination) &&
                strlen($destination) <= 2048 &&
                $destination !== '.' &&
                count(array_unique($names)) === count($names);

            if ($valid) {
                foreach ($names as $name) {
                    if (
                        !is_string($name) ||
                        !preg_match('/\A[^\/\x00-\x1f\x5c\x7f]{1,255}\z/D', $name) ||
                        $name === '.' || $name === '..'
                    ) {
                        $valid = false;
                        break;
                    }
                }
            }

            $response = array(
                'ok' => false,
                'error' => 'Invalid transfer request.'
            );
            $status = 400;

            if ($valid) {
                $payload = json_encode(array(
                    'operation' => $operation,
                    'directory' => $relative_path,
                    'destination' => $destination,
                    'names' => array_values($names)
                ));

                $conn = @stream_socket_client(
                    'unix://' . $site_socket_path,
                    $errno, $errstr, 5
                );

                if ($conn === false) {
                    $status = 503;
                    $response['error'] =
                        'File Manager service unavailable.';
                } elseif (!is_string($payload)) {
                    fclose($conn);
                    $response['error'] = 'Invalid transfer payload.';
                } else {
                    stream_set_timeout($conn, 60);

                    $message = $payload . "\n";
                    $offset = 0;
                    $length = strlen($message);

                    while ($offset < $length) {
                        $written = @fwrite(
                            $conn, substr($message, $offset)
                        );

                        if ($written === false || $written === 0) {
                            break;
                        }

                        $offset += $written;
                    }

                    $raw = $offset === $length
                        ? @fgets($conn, 65536)
                        : false;

                    $meta = stream_get_meta_data($conn);
                    fclose($conn);

                    $reply = (
                        !$meta['timed_out'] && is_string($raw)
                    ) ? json_decode($raw, true) : null;

                    if (is_array($reply) &&
                        is_bool($reply['ok'] ?? null)) {
                        $response = $reply;
                        $status = $reply['ok'] ? 200 : 409;
                    } else {
                        $status = 503;
                        $response['error'] =
                            'Transfer service did not confirm the result.';
                    }
                }
            }

            while (ob_get_level() > 0) {
                ob_end_clean();
            }

            http_response_code($status);
            header('Content-Type: application/json; charset=utf-8');
            header('Cache-Control: private, no-store');
            header('X-Content-Type-Options: nosniff');
            echo json_encode($response);
            exit;
        }

        // Restricted development pilot: ZIP Selected.
        if ($_SERVER['REQUEST_METHOD'] === 'POST') {
            $app->auth->csrf_token_check('POST');

            if (($_POST['pp_action'] ?? '') === 'trash_purge_files') {
                $ids = $_POST['item_ids'] ?? null;

                $valid = is_array($ids) &&
                    count($ids) >= 1 &&
                    count($ids) <= 50 &&
                    count(array_unique($ids, SORT_REGULAR)) === count($ids);

                if ($valid) {
                    foreach ($ids as $id) {
                        if (!is_string($id) ||
                            !preg_match('/\A[a-f0-9]{32}\z/D', $id)) {
                            $valid = false;
                            break;
                        }
                    }
                }

                if (!$valid) {
                    http_response_code(400);
                    $result = array(
                        'ok' => false,
                        'error' => 'Invalid trash selection.'
                    );
                } else {
                    $payload = json_encode(array(
                        'operation' => 'trash_purge_files',
                        'directory' => '',
                        'item_ids' => array_values($ids)
                    ));

                    if ($payload === false || strlen($payload) > 4000) {
                        http_response_code(400);
                        $result = array(
                            'ok' => false,
                            'error' => 'Selection too large.'
                        );
                    } else {
                        $conn = @stream_socket_client(
                            'unix://' . $site_socket_path,
                            $errno, $errstr, 5
                        );

                        if ($conn === false) {
                            http_response_code(503);
                            $result = array(
                                'ok' => false,
                                'error' => 'File service unavailable.'
                            );
                        } else {
                            stream_set_timeout($conn, 30);
                            $payload .= "\n";
                            $offset = 0;

                            while ($offset < strlen($payload)) {
                                $n = @fwrite(
                                    $conn,
                                    substr($payload, $offset)
                                );
                                if ($n === false || $n === 0) {
                                    break;
                                }
                                $offset += $n;
                            }

                            $raw = $offset === strlen($payload)
                                ? @fgets($conn, 16384) : false;

                            $meta = stream_get_meta_data($conn);
                            fclose($conn);

                            $result = (!$meta['timed_out'] &&
                                is_string($raw))
                                ? json_decode($raw, true) : null;

                            if (!is_array($result) ||
                                ($result['ok'] ?? false) !== true ||
                                !is_array($result['deleted'] ?? null) ||
                                !is_array($result['failed'] ?? null)) {
                                http_response_code(400);
                                $result = array(
                                    'ok' => false,
                                    'error' => 'Permanent deletion was not confirmed. Refresh Trash before retrying.'
                                );
                            }
                        }
                    }
                }

                $next_csrf = $app->auth->csrf_token_get(
                    'plazapanel_filemanager'
                );

                $result['csrf_id'] = $next_csrf['csrf_id'];
                $result['csrf_key'] = $next_csrf['csrf_key'];

                while (ob_get_level() > 0) {
                    ob_end_clean();
                }

                header('Content-Type: application/json; charset=utf-8');
                header('Cache-Control: private, no-store');
                header('X-Content-Type-Options: nosniff');

                echo json_encode($result);
                exit;
            }

            if (($_POST['pp_action'] ?? '') === 'create_folder') {
                $name = $_POST['name'] ?? null;

                if (
                    !is_string($name) ||
                    $name === '' ||
                    $name === '.' ||
                    $name === '..' ||
                    strlen($name) > 255 ||
                    preg_match('~[\\\\/\x00-\x1f\x7f]~', $name)
                ) {
                    http_response_code(400);
                    $result = array(
                        'ok' => false,
                        'error' => 'Invalid folder name.'
                    );
                } else {
                    $payload = json_encode(array(
                        'operation' => 'create_folder',
                        'directory' => $relative_path,
                        'name' => $name
                    ));

                    $conn = @stream_socket_client(
                        'unix://' . $site_socket_path,
                        $errno, $errstr, 5
                    );

                    if ($conn === false || $payload === false) {
                        if (is_resource($conn)) fclose($conn);
                        http_response_code(503);
                        $result = array(
                            'ok' => false,
                            'error' => 'File service unavailable.'
                        );
                    } else {
                        stream_set_timeout($conn, 30);
                        $payload .= "\n";
                        $offset = 0;

                        while ($offset < strlen($payload)) {
                            $n = @fwrite(
                                $conn,
                                substr($payload, $offset)
                            );

                            if ($n === false || $n === 0) break;
                            $offset += $n;
                        }

                        $raw = $offset === strlen($payload)
                            ? @fgets($conn, 16384) : false;

                        $meta = stream_get_meta_data($conn);
                        fclose($conn);

                        $result = (!$meta['timed_out'] && is_string($raw))
                            ? json_decode($raw, true) : null;

                        if (!is_array($result) ||
                            !is_bool($result['ok'] ?? null)) {
                            http_response_code(400);
                            $result = array(
                                'ok' => false,
                                'error' => 'Folder creation was not confirmed.'
                            );
                        }
                    }
                }

                $next_csrf = $app->auth->csrf_token_get(
                    'plazapanel_filemanager'
                );

                $result['csrf_id'] = $next_csrf['csrf_id'];
                $result['csrf_key'] = $next_csrf['csrf_key'];

                while (ob_get_level() > 0) ob_end_clean();

                header('Content-Type: application/json; charset=utf-8');
                header('Cache-Control: private, no-store');
                header('X-Content-Type-Options: nosniff');

                echo json_encode($result);
                exit;
            }


            if (in_array(
                $_POST['pp_action'] ?? '',
                array('edit_read', 'edit_save'),
                true
            )) {
                $action = $_POST['pp_action'];
                $name = $_POST['name'] ?? null;

                $result = array(
                    'ok' => false,
                    'error' => 'Editor request failed.'
                );
                $status = 400;

                $valid_name = is_string($name)
                    && $name !== ''
                    && $name !== '.'
                    && $name !== '..'
                    && strlen($name) <= 255
                    && !preg_match('~[\\\\/\x00-\x1f\x7f]~', $name);

                if (!$valid_name) {
                    $result['error'] = 'Invalid filename.';
                } else {
                    $request = array(
                        'operation' => $action,
                        'directory' => $relative_path,
                        'name' => $name
                    );

                    if ($action === 'edit_save') {
                        $content = $_POST['content'] ?? null;
                        $version = $_POST['version'] ?? null;
                        $inode = $_POST['inode'] ?? null;

                        if (
                            !is_string($content) ||
                            strlen($content) > 262144 ||
                            !is_string($version) ||
                            !preg_match('/^[a-f0-9]{64}$/', $version) ||
                            !is_string($inode) ||
                            !ctype_digit($inode) ||
                            strlen($inode) > 18
                        ) {
                            $result['error'] = 'Invalid editor content or version.';
                            $request = null;
                        } else {
                            $request['content'] = $content;
                            $request['version'] = $version;
                            $request['inode'] = (int)$inode;
                        }
                    }

                    if ($request !== null) {
                        $payload = json_encode(
                            $request,
                            JSON_UNESCAPED_UNICODE
                        );

                        if (
                            !is_string($payload) ||
                            strlen($payload) > 2097152
                        ) {
                            $result['error'] = 'Editor request too large.';
                        } else {
                            $conn = @stream_socket_client(
                                'unix://' . $site_socket_path,
                                $errno,
                                $errstr,
                                5
                            );

                            if ($conn === false) {
                                $status = 503;
                                $result['error'] = 'File service unavailable.';
                            } else {
                                stream_set_timeout($conn, 30);

                                $payload .= "\n";
                                $written = 0;
                                $length = strlen($payload);

                                while ($written < $length) {
                                    $n = @fwrite(
                                        $conn,
                                        substr($payload, $written)
                                    );

                                    if ($n === false || $n === 0) {
                                        break;
                                    }

                                    $written += $n;
                                }

                                $raw = $written === $length
                                    ? @fgets($conn, 2097152)
                                    : false;

                                $meta = stream_get_meta_data($conn);
                                fclose($conn);

                                $answer = (
                                    !$meta['timed_out'] &&
                                    is_string($raw)
                                ) ? json_decode($raw, true) : null;

                                if (
                                    is_array($answer) &&
                                    is_bool($answer['ok'] ?? null)
                                ) {
                                    $result = $answer;
                                    $status = $answer['ok'] ? 200 : 409;
                                } else {
                                    $status = 502;
                                    $result['error'] = 'Invalid file service response.';
                                }
                            }
                        }
                    }
                }

                $next_csrf = $app->auth->csrf_token_get(
                    'plazapanel_filemanager'
                );

                $result['csrf_id'] = $next_csrf['csrf_id'];
                $result['csrf_key'] = $next_csrf['csrf_key'];

                while (ob_get_level() > 0) {
                    ob_end_clean();
                }

                http_response_code($status);
                header('Content-Type: application/json; charset=utf-8');
                header('Cache-Control: private, no-store');
                header('X-Content-Type-Options: nosniff');

                echo json_encode($result);
                exit;
            }


            if (($_POST['pp_action'] ?? '') === 'create_file') {
                $name = $_POST['name'] ?? null;

                $result = array(
                    'ok' => false,
                    'error' => 'Could not create file.'
                );
                $status = 400;

                $valid = is_string($name)
                    && $name !== ''
                    && $name !== '.'
                    && $name !== '..'
                    && strlen($name) <= 255
                    && !preg_match('~[\\\\/\x00-\x1f\x7f]~', $name);

                if (!$valid) {
                    $result['error'] = 'Invalid filename.';
                } else {
                    $payload = json_encode(array(
                        'operation' => 'create_file',
                        'directory' => $relative_path,
                        'name' => $name
                    ));

                    if (!is_string($payload) || strlen($payload) > 4000) {
                        $result['error'] = 'Invalid create-file request.';
                    } else {
                        $conn = @stream_socket_client(
                            'unix://' . $site_socket_path,
                            $errno,
                            $errstr,
                            5
                        );

                        if ($conn === false) {
                            $status = 503;
                            $result['error'] = 'File service unavailable.';
                        } else {
                            stream_set_timeout($conn, 30);

                            $payload .= "\n";
                            $written = 0;

                            while ($written < strlen($payload)) {
                                $count = @fwrite(
                                    $conn,
                                    substr($payload, $written)
                                );

                                if ($count === false || $count === 0) {
                                    break;
                                }

                                $written += $count;
                            }

                            $raw = $written === strlen($payload)
                                ? @fgets($conn, 16384)
                                : false;

                            $meta = stream_get_meta_data($conn);
                            fclose($conn);

                            $answer = (
                                !$meta['timed_out'] &&
                                is_string($raw)
                            ) ? json_decode($raw, true) : null;

                            if (
                                is_array($answer) &&
                                is_bool($answer['ok'] ?? null)
                            ) {
                                $result = $answer;
                                $status = $answer['ok'] ? 200 : 409;
                            } else {
                                $status = 502;
                                $result['error'] = 'Invalid file service response.';
                            }
                        }
                    }
                }

                $next_csrf = $app->auth->csrf_token_get(
                    'plazapanel_filemanager'
                );

                $result['csrf_id'] = $next_csrf['csrf_id'];
                $result['csrf_key'] = $next_csrf['csrf_key'];

                while (ob_get_level() > 0) {
                    ob_end_clean();
                }

                http_response_code($status);
                header('Content-Type: application/json; charset=utf-8');
                header('Cache-Control: private, no-store');
                header('X-Content-Type-Options: nosniff');

                echo json_encode($result);
                exit;
            }

            if (($_POST['pp_action'] ?? '') === 'rename_item') {
                $old = $_POST['old_name'] ?? null;
                $new = $_POST['new_name'] ?? null;

                $valid_name = static function ($name) {
                    return is_string($name) &&
                        $name !== '' &&
                        $name !== '.' &&
                        $name !== '..' &&
                        strlen($name) <= 255 &&
                        !preg_match('~[\\\\/\x00-\x1f\x7f]~', $name);
                };

                $result = array(
                    'ok' => false,
                    'error' => 'Rename could not be completed.'
                );
                $status = 400;

                if (!$valid_name($old) || !$valid_name($new)) {
                    $result['error'] = 'Invalid file or folder name.';
                } else {
                    $payload = json_encode(array(
                        'operation' => 'rename_item',
                        'directory' => $relative_path,
                        'old_name' => $old,
                        'new_name' => $new
                    ));

                    if (!is_string($payload) || strlen($payload) > 4000) {
                        $result['error'] = 'Rename request is too large.';
                    } else {
                        $conn = @stream_socket_client(
                            'unix://' . $site_socket_path,
                            $errno,
                            $errstr,
                            5
                        );

                        if ($conn === false) {
                            $status = 503;
                            $result['error'] = 'File service unavailable.';
                        } else {
                            stream_set_timeout($conn, 30);

                            $payload .= "\n";
                            $offset = 0;

                            while ($offset < strlen($payload)) {
                                $n = @fwrite(
                                    $conn,
                                    substr($payload, $offset)
                                );

                                if ($n === false || $n === 0) break;
                                $offset += $n;
                            }

                            $raw = $offset === strlen($payload)
                                ? @fgets($conn, 16384) : false;

                            $meta = stream_get_meta_data($conn);
                            fclose($conn);

                            $reply = (!$meta['timed_out'] &&
                                is_string($raw))
                                ? json_decode($raw, true) : null;

                            if (is_array($reply) &&
                                is_bool($reply['ok'] ?? null)) {
                                $result = $reply;
                                $status = $reply['ok'] ? 200 : 409;
                            }
                        }
                    }
                }

                $next_csrf = $app->auth->csrf_token_get(
                    'plazapanel_filemanager'
                );

                $result['csrf_id'] = $next_csrf['csrf_id'];
                $result['csrf_key'] = $next_csrf['csrf_key'];

                while (ob_get_level() > 0) {
                    ob_end_clean();
                }

                http_response_code($status);
                header('Content-Type: application/json; charset=utf-8');
                header('Cache-Control: private, no-store');
                header('X-Content-Type-Options: nosniff');

                echo json_encode($result);
                exit;
            }

            if (in_array(
                $_POST['pp_action'] ?? '',
                array('trash_list', 'trash_restore'),
                true
            )) {
                $action = $_POST['pp_action'];

                $request = array(
                    'operation' => $action,
                    'directory' => $relative_path
                );

                if ($action === 'trash_restore') {
                    $item_id = $_POST['item_id'] ?? null;

                    if (!is_string($item_id) ||
                        !preg_match('/\A[a-f0-9]{32}\z/D', $item_id)) {
                        http_response_code(400);
                        header('Content-Type: application/json');
                        echo json_encode(array(
                            'ok' => false,
                            'error' => 'Invalid trash item ID.'
                        ));
                        exit;
                    }

                    $request['item_id'] = $item_id;
                }

                $payload = json_encode($request) . "\n";

                $conn = @stream_socket_client(
                    'unix://' . $site_socket_path,
                    $errno, $errstr, 5
                );

                if ($conn === false) {
                    http_response_code(503);
                    header('Content-Type: application/json');
                    echo json_encode(array(
                        'ok' => false,
                        'error' => 'File service unavailable.'
                    ));
                    exit;
                }

                stream_set_timeout($conn, 30);
                $offset = 0;

                while ($offset < strlen($payload)) {
                    $n = @fwrite($conn, substr($payload, $offset));
                    if ($n === false || $n === 0) {
                        break;
                    }
                    $offset += $n;
                }

                $raw = $offset === strlen($payload)
                    ? @fgets($conn, 262144) : false;

                $meta = stream_get_meta_data($conn);
                fclose($conn);

                $result = (!$meta['timed_out'] && is_string($raw))
                    ? json_decode($raw, true) : null;

                if (!is_array($result) ||
                    ($result['ok'] ?? false) !== true) {
                    http_response_code(400);
                    $result = array(
                        'ok' => false,
                        'error' => 'Trash request failed. Check the original directory or destination filename.'
                    );
                }

                while (ob_get_level() > 0) {
                    ob_end_clean();
                }

                header('Content-Type: application/json; charset=utf-8');
                header('Cache-Control: private, no-store');
                header('X-Content-Type-Options: nosniff');

                $next_csrf = $app->auth->csrf_token_get(
                    'plazapanel_filemanager'
                );

                $result['csrf_id'] = $next_csrf['csrf_id'];
                $result['csrf_key'] = $next_csrf['csrf_key'];

                echo json_encode($result);
                exit;
            }

            if (($_POST['pp_action'] ?? '') === 'trash_selected') {
                $names = $_POST['selected'] ?? null;

                if (!is_array($names) ||
                    count($names) < 1 ||
                    count($names) > 50 ||
                    count(array_unique($names, SORT_REGULAR)) !== count($names)) {
                    http_response_code(400);
                    header('Content-Type: application/json');
                    echo json_encode(array(
                        'ok' => false,
                        'error' => 'Invalid selection.'
                    ));
                    exit;
                }

                foreach ($names as $name) {
                    if (!is_string($name) ||
                        strlen($name) < 1 ||
                        strlen($name) > 255 ||
                        $name === '.' || $name === '..' ||
                        strpos($name, '/') !== false ||
                        strpos($name, "\\") !== false ||
                        strpos($name, "\0") !== false) {
                        http_response_code(400);
                        header('Content-Type: application/json');
                        echo json_encode(array(
                            'ok' => false,
                            'error' => 'Invalid selected filename.'
                        ));
                        exit;
                    }
                }

                $payload = json_encode(array(
                    'operation' => 'trash_selected',
                    'directory' => $relative_path,
                    'names' => array_values($names)
                ));

                if ($payload === false || strlen($payload) > 4000) {
                    http_response_code(400);
                    header('Content-Type: application/json');
                    echo json_encode(array(
                        'ok' => false,
                        'error' => 'Selection too large.'
                    ));
                    exit;
                }

                $conn = @stream_socket_client(
                    'unix://' . $site_socket_path,
                    $errno, $errstr, 5
                );

                if ($conn === false) {
                    http_response_code(503);
                    header('Content-Type: application/json');
                    echo json_encode(array(
                        'ok' => false,
                        'error' => 'File service unavailable.'
                    ));
                    exit;
                }

                stream_set_timeout($conn, 30);
                $payload .= "\n";
                $offset = 0;

                while ($offset < strlen($payload)) {
                    $n = @fwrite($conn, substr($payload, $offset));
                    if ($n === false || $n === 0) {
                        break;
                    }
                    $offset += $n;
                }

                $raw = $offset === strlen($payload)
                    ? @fgets($conn, 8192) : false;

                $meta = stream_get_meta_data($conn);
                fclose($conn);

                $result = (!$meta['timed_out'] && is_string($raw))
                    ? json_decode($raw, true) : null;

                if (!is_array($result) ||
                    ($result['ok'] ?? false) !== true ||
                    ($result['count'] ?? null) !== count($names)) {
                    http_response_code(400);
                    $result = array(
                        'ok' => false,
                        'error' => 'Trash operation failed. Refresh the listing before retrying.'
                    );
                }

                while (ob_get_level() > 0) {
                    ob_end_clean();
                }

                header('Content-Type: application/json; charset=utf-8');
                header('Cache-Control: no-store');
                header('X-Content-Type-Options: nosniff');

                echo json_encode($result);
                exit;
            }

            if (($_POST['pp_action'] ?? '') === 'download_file') {
                $filename = $_POST['download_name'] ?? null;

                if (!is_string($filename) ||
                    strlen($filename) < 1 ||
                    strlen($filename) > 255 ||
                    $filename === '.' || $filename === '..' ||
                    strpos($filename, '/') !== false ||
                    strpos($filename, "\\") !== false ||
                    strpos($filename, "\0") !== false) {
                    http_response_code(400);
                    exit('Invalid download filename.');
                }

                $download_request = json_encode(array(
                    'operation' => 'download_file',
                    'directory' => $relative_path,
                    'filename' => $filename
                ));

                if ($download_request === false ||
                    strlen($download_request) > 4000) {
                    http_response_code(400);
                    exit('Invalid download request.');
                }

                $download_socket = @stream_socket_client(
                    'unix://' . $site_socket_path,
                    $download_errno, $download_error, 5
                );

                if ($download_socket === false) {
                    http_response_code(503);
                    exit('Download service unavailable.');
                }

                stream_set_timeout($download_socket, 30);

                $payload = $download_request . "\n";
                $written = 0;

                while ($written < strlen($payload)) {
                    $n = @fwrite(
                        $download_socket,
                        substr($payload, $written)
                    );

                    if ($n === false || $n === 0) {
                        break;
                    }

                    $written += $n;
                }

                $raw = false;

                if ($written === strlen($payload)) {
                    $raw = @fgets($download_socket, 12000000);
                }

                $meta = stream_get_meta_data($download_socket);
                fclose($download_socket);

                $result = (!$meta['timed_out'] && is_string($raw))
                    ? json_decode($raw, true) : null;

                if (!is_array($result) ||
                    ($result['ok'] ?? false) !== true ||
                    ($result['filename'] ?? null) !== $filename ||
                    !is_int($result['size'] ?? null) ||
                    $result['size'] > 8388608 ||
                    $result['size'] < 0 ||
                    !is_string($result['content'] ?? null)) {
                    http_response_code(400);
                    exit('Download rejected or file exceeds the limit.');
                }

                $bytes = base64_decode($result['content'], true);

                if ($bytes === false ||
                    strlen($bytes) !== $result['size']) {
                    http_response_code(502);
                    exit('Invalid response from download service.');
                }

                $fallback = preg_replace(
                    '/[^A-Za-z0-9._-]/',
                    '_',
                    $filename
                );

                if (!$fallback) {
                    $fallback = 'download.bin';
                }

                header('Content-Type: application/octet-stream');
                header(
                    'Content-Disposition: attachment; filename="' .
                    $fallback . '"; filename*=UTF-8' . "''" .
                    rawurlencode($filename)
                );
                header('Content-Length: ' . strlen($bytes));
                header('Cache-Control: private, no-store');
                header('X-Content-Type-Options: nosniff');

                echo $bytes;
                exit;
            }

            if (($_POST['pp_action'] ?? '') !== 'zip_selected') {
                $app->error('Unsupported File Manager action.');
                exit;
            }

            $names = $_POST['selected'] ?? null;
            $destination = $_POST['archive_name'] ?? null;

            if (!is_array($names) || count($names) < 1 ||
                count($names) > 50 || !is_string($destination) ||
                !preg_match('/\\A[A-Za-z0-9][A-Za-z0-9._-]{0,99}\\.zip\\z/D',
                    $destination)) {
                $app->error('Invalid archive selection.');
                exit;
            }

            foreach ($names as $name) {
                if (!is_string($name) ||
                    !preg_match('/\\A[^\\/\\x00\\x5c]{1,255}\\z/D', $name) ||
                    $name === '.' || $name === '..') {
                    $app->error('Invalid selected filename.');
                    exit;
                }
            }

            if (count(array_unique($names)) !== count($names)) {
                $app->error('Duplicate selection.');
                exit;
            }

            $zip_request = json_encode(array(
                'operation' => 'zip_selected',
                'directory' => $relative_path,
                'names' => array_values($names),
                'destination' => $destination
            ));

            if ($zip_request === false || strlen($zip_request) > 4000) {
                $app->error('Selection is too large.');
                exit;
            }

            $zip_socket = @stream_socket_client(
                'unix://' . $site_socket_path,
                $zip_errno, $zip_error, 5
            );

            if ($zip_socket === false) {
                $app->error('ZIP service unavailable.');
                exit;
            }

            stream_set_timeout($zip_socket, 30);
            $sent = @fwrite($zip_socket, $zip_request . "\n");
            $zip_raw = $sent === false ? false : @fgets($zip_socket, 8192);
            $zip_meta = stream_get_meta_data($zip_socket);
            fclose($zip_socket);

            $zip_result = (!$zip_meta['timed_out'] && is_string($zip_raw))
                ? json_decode($zip_raw, true) : null;

            if (!is_array($zip_result) ||
                ($zip_result['ok'] ?? false) !== true ||
                ($zip_result['archive'] ?? null) !== $destination) {
                header('Content-Type: application/json; charset=utf-8');
                echo json_encode(array(
                    'ok' => false,
                    'error' => 'ZIP worker rejected the request.'
                ));
                exit;
            }

            while (ob_get_level() > 0) {
                ob_end_clean();
            }

            header('Content-Type: application/json; charset=utf-8');
            header('Cache-Control: no-store');
            header('X-Content-Type-Options: nosniff');

            echo json_encode(array(
                'ok' => true,
                'archive' => $destination
            ));
            exit;
        }

        $request = json_encode(array(
            'operation' => 'list',
            'directory' => $relative_path,
            'page' => $page,
            'per_page' => $per_page
        ));

        $socket = @stream_socket_client(
            'unix://' . $site_socket_path,
            $socket_errno,
            $socket_error,
            5
        );

        if ($socket === false) {
            $listing_error = 'File listing service is unavailable.';
        } else {
            stream_set_timeout($socket, 10);
            $written = @fwrite($socket, $request . "\n");
            $raw = $written === false ? false : @fgets($socket, 1048577);
            $timed_out = stream_get_meta_data($socket)['timed_out'];
            fclose($socket);

            $decoded = (!$timed_out && is_string($raw))
                ? json_decode($raw, true) : null;

            if (
                is_array($decoded) &&
                ($decoded['ok'] ?? false) === true &&
                ($decoded['directory'] ?? null) === '/' . $relative_path &&
                ($decoded['page'] ?? null) === $page &&
                ($decoded['per_page'] ?? null) === $per_page &&
                isset($decoded['entries']) &&
                is_array($decoded['entries']) &&
                count($decoded['entries']) <= $per_page &&
                isset($decoded['total'], $decoded['total_pages']) &&
                is_int($decoded['total']) &&
                is_int($decoded['total_pages'])
            ) {
                $listing_available = 1;
                $total_entries = $decoded['total'];
                $total_pages = $decoded['total_pages'];
                $has_previous = $page > 1 ? 1 : 0;
                $has_next = $page < $total_pages ? 1 : 0;

                foreach ($decoded['entries'] as $entry) {
                    if (
                        !is_array($entry) ||
                        !isset($entry['name'], $entry['type']) ||
                        !is_string($entry['name']) ||
                        $entry['name'] === '' ||
                        $entry['name'] === '.' ||
                        $entry['name'] === '..' ||
                        strlen($entry['name']) > 255 ||
                        strpos($entry['name'], '/') !== false ||
                        strpos($entry['name'], chr(92)) !== false ||
                        strpos($entry['name'], chr(0)) !== false ||
                        !in_array($entry['type'], array('file', 'directory'), true)
                    ) {
                        continue;
                    }

                    // Hidden folders are system folders, not user
                    // files: .plazapanel-trash is reached through the
                    // Trash button, .ssh through SSH/SFTP, and
                    // .composer is a cache. They are never linked
                    // into, because the directory check above rejects
                    // hidden path segments. Hidden files (.htaccess
                    // and similar) stay listed and editable.
                    // The real home/ folder IS offered as a link now:
                    // it holds the site's own shell-user homes
                    // (home/<shelluser>/), which the file manager
                    // can browse; the socket enforces per-site
                    // ownership there.
                    if (
                        $entry['type'] === 'directory' &&
                        $entry['name'][0] === '.'
                    ) {
                        $hidden_system_entries++;
                        continue;
                    }

                    $child_url = '';
                    if ($entry['type'] === 'directory' && count($parts) < 32) {
                        $child_url =
                            'sites/plazapanel_filemanager.php?domain_id=' .
                            $website_id . '&dir=' .
                            rawurlencode($current_directory . '/' . $entry['name']);
                    }

                    $file_entries[] = array(
                        'selectable' => 1,
                        'name' => htmlspecialchars(
                            $entry['name'], ENT_QUOTES, 'UTF-8'
                        ),
                        'open_url' => $child_url,
                        'kind' => $entry['type'] === 'directory'
                            ? 'Folder' : 'File',
                        'size' => isset($entry['size']) &&
                            is_int($entry['size'])
                            ? (string)$entry['size'] . ' bytes'
                            : '—'
                    );
                }

                // Folders first, then files, each alphabetical, so
                // the website's own folders lead the listing.
                usort($file_entries, function ($a, $b) {
                    if ($a['kind'] !== $b['kind']) {
                        return $a['kind'] === 'Folder' ? -1 : 1;
                    }
                    return strcasecmp($a['name'], $b['name']);
                });
            } else {
                $listing_error = is_array($decoded) &&
                    isset($decoded['error']) && is_string($decoded['error'])
                    ? 'Directory cannot be listed.'
                    : 'Invalid response from listing service.';
            }
        }
    }

    $base_page_url = 'sites/plazapanel_filemanager.php?domain_id=' .
        $website_id . '&dir=' . rawurlencode($current_directory) .
        '&per_page=' . $per_page;

    $csrf = $app->auth->csrf_token_get('plazapanel_filemanager');
    $app->tpl->setVar('pp_csrf_id', $csrf['csrf_id']);
    $app->tpl->setVar('pp_csrf_key', $csrf['csrf_key']);
    $app->tpl->setVar(
        'pp_zip_url',
        'sites/plazapanel_filemanager.php?domain_id=' .
        $website_id . '&dir=' . rawurlencode($current_directory)
    );

    $app->tpl->setVar('plazapanel_per_page', $per_page);

    foreach (array(25, 50, 100) as $size) {
        $app->tpl->setVar(
            'plazapanel_size_' . $size . '_url',
            'sites/plazapanel_filemanager.php?domain_id=' .
            $website_id . '&dir=' . rawurlencode($current_directory) .
            '&per_page=' . $size . '&page=1'
        );
    }

    $app->tpl->setVar('plazapanel_page', $page);
    $app->tpl->setVar('plazapanel_total_pages', $total_pages);
    $app->tpl->setVar('plazapanel_total_entries', $total_entries);
    $app->tpl->setVar('plazapanel_has_previous', $has_previous);
    $app->tpl->setVar('plazapanel_has_next', $has_next);
    $app->tpl->setVar(
        'plazapanel_previous_url',
        $base_page_url . '&page=' . max(1, $page - 1)
    );
    $app->tpl->setVar(
        'plazapanel_next_url',
        $base_page_url . '&page=' . ($page + 1)
    );
    $app->tpl->setVar(
        'plazapanel_listing_error',
        htmlspecialchars($listing_error, ENT_QUOTES, 'UTF-8')
    );
    $app->tpl->setVar(
        'plazapanel_directory_notice',
        htmlspecialchars($directory_notice, ENT_QUOTES, 'UTF-8')
    );
    $app->tpl->setVar(
        'plazapanel_hidden_system_entries',
        $hidden_system_entries
    );

    // PlazaPanel: virtual website home navigation.
    // The existing website authorization check runs before this code.
    // No parent-directory filesystem access is granted here.

    $website_id = (int)$selected_site['domain_id'];

    $home_url = 'sites/plazapanel_filemanager.php?domain_id=' .
        $website_id;

    $web_url = $home_url . '&dir=web';
    $django_url = $home_url . '&dir=django';

    $app->tpl->setVar(
        'plazapanel_at_home',
        $current_directory === 'home' ? 1 : 0
    );

    $app->tpl->setVar('plazapanel_home_url', $home_url);

    // 'home' now lists the real site root through the file socket
    // above; no virtual entries are substituted.

    $parent_directory = 'home';
    if ($current_directory !== 'home' &&
        !in_array(
            $current_directory,
            array('web', 'django'),
            true
        )) {
        $position = strrpos($current_directory, '/');
        $parent_directory = $position === false
            ? 'home' : substr($current_directory, 0, $position);
    }

    $parent_url = $home_url;
    if ($parent_directory !== 'home') {
        $parent_url .= '&dir=' . rawurlencode($parent_directory);
    }

    $app->tpl->setVar('plazapanel_parent_url', $parent_url);
    // The breadcrumb shows the real folder path: 'home/home'
    // displays as 'home', 'home/home/<shelluser>' as
    // 'home/<shelluser>'.
    $location_display = $current_directory;
    if (
        $current_directory === 'home/home' ||
        strpos($current_directory, 'home/home/') === 0
    ) {
        $location_display = substr($current_directory, 5);
    }
    $app->tpl->setVar(
        'plazapanel_location',
        htmlspecialchars($location_display, ENT_QUOTES, 'UTF-8')
    );

    $app->tpl->setloop('plazapanel_entries', $file_entries);
    $app->tpl->setVar('listing_available', $listing_available);
    $app->tpl->setVar('has_file_entries', count($file_entries) > 0 ? 1 : 0);

    $app->tpl->setVar('show_selected_site', 1);
    $app->tpl->setVar(
        'selected_site_name',
        htmlspecialchars($selected_site['domain'], ENT_QUOTES, 'UTF-8')
    );

    // Django hosting approval for this website (toggle lives in
    // the File Manager; administrators only, see django_toggle).
    $app->tpl->setVar(
        'plazapanel_django_approved',
        $selected_site['plazapanel_django_enabled'] === 'y' ? 1 : 0
    );
    $app->tpl->setVar(
        'plazapanel_django_admin',
        $app->auth->is_admin() ? 1 : 0
    );
}

$app->tpl->pparse();
