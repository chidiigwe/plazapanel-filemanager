<?php
/*
 * PlazaPanel Django Hosting
 * Stage 1: authorized website selection and workspace status.
 *
 * Read-only. No privileged provisioning actions.
 */

require_once '../../lib/config.inc.php';
require_once '../../lib/app.inc.php';

$app->auth->check_module_permissions('sites');
$app->uses('tpl,tform');

$app->tpl->newTemplate('templates/plazapanel_django.htm');
$app->tpl_defaults();

$pilot_id = (int)$app->auth->get_user_id();
$pilot_type = $_SESSION['s']['user']['typ'] ?? '';

$pilot_allowed =
    ($pilot_id === 1 && $pilot_type === 'admin') ||
    ($pilot_id === 2 && $pilot_type === 'user');

if (!$pilot_allowed) {
    $app->error('Django Hosting is not enabled for this account.');
}

$auth_sql = $app->tform->getAuthSQL('r', 'web_domain');

$records = $app->db->queryAllRecords(
    "SELECT domain_id, domain, server_id, system_user, document_root, plazapanel_django_enabled
     FROM web_domain
     WHERE type = 'vhost'
       AND parent_domain_id = 0
       AND active = 'y'
       AND $auth_sql
     ORDER BY domain"
);

$websites = array();

if (is_array($records)) {
    foreach ($records as $record) {
        $id = (int)$record['domain_id'];

        $websites[] = array(
            'domain_id' => $id,
            'domain' => htmlspecialchars(
                $record['domain'], ENT_QUOTES, 'UTF-8'
            ),
            'open_url' =>
                'sites/plazapanel_django.php?domain_id=' . $id
        );
    }
}

$app->tpl->setloop('websites', $websites);
$app->tpl->setVar('has_websites', count($websites) > 0 ? 1 : 0);
$app->tpl->setVar('show_selected_site', 0);

if (isset($_GET['domain_id'])) {
    $id = filter_var(
        $_GET['domain_id'],
        FILTER_VALIDATE_INT,
        array('options' => array('min_range' => 1))
    );

    if ($id === false) {
        $app->error('Invalid website identifier.');
    }

    $site = $app->db->queryOneRecord(
        "SELECT domain_id, domain, server_id, system_user, document_root, plazapanel_django_enabled
         FROM web_domain
         WHERE domain_id = ?
           AND type = 'vhost'
           AND parent_domain_id = 0
           AND active = 'y'
           AND $auth_sql",
        $id
    );

    if (!$site) {
        $app->error('Website not authorized.');
    }


    // Only administrators may change Django hosting approval.
    // No privileged provisioning is executed by PHP.
    if ($_SERVER['REQUEST_METHOD'] === 'POST') {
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

        if (!in_array($value, array('y', 'n'), true)) {
            http_response_code(400);
            header('Content-Type: application/json');
            echo json_encode(array(
                'ok' => false,
                'error' => 'Invalid approval value.'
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
            $id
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

    $django_approved =
        $site['plazapanel_django_enabled'] === 'y';

    $app->tpl->setVar(
        'django_approved',
        $django_approved ? 1 : 0
    );

    $app->tpl->setVar(
        'django_admin',
        $app->auth->is_admin() ? 1 : 0
    );

    if ($app->auth->is_admin()) {
        $token = $app->auth->csrf_token_get(
            'plazapanel_django'
        );

        $app->tpl->setVar(
            'django_csrf_id',
            $token['csrf_id']
        );
        $app->tpl->setVar(
            'django_csrf_key',
            $token['csrf_key']
        );
    }

    $app->tpl->setVar(
        'django_action_url',
        'sites/plazapanel_django.php?domain_id=' . $id
    );

    $system_user = $site['system_user'];

    if (!preg_match('/^web[1-9][0-9]*$/D', $system_user)) {
        $app->error('Invalid website Unix identity.');
    }

    /*
     * Local pilot status only.
     * Do not treat socket existence as authorization.
     * The privileged backend will need independent checks.
     */
    $socket = '/run/plazapanel-django-' .
        $system_user . '.sock';

    $available =
        $django_approved && file_exists($socket);

    $app->tpl->setVar('show_selected_site', 1);
    $app->tpl->setVar(
        'selected_site_name',
        htmlspecialchars($site['domain'], ENT_QUOTES, 'UTF-8')
    );
    $app->tpl->setVar(
        'selected_system_user',
        htmlspecialchars($system_user, ENT_QUOTES, 'UTF-8')
    );
    $app->tpl->setVar('django_available', $available ? 1 : 0);

    $app->tpl->setVar(
        'django_workspace',
        htmlspecialchars(
            rtrim($site['document_root'], '/') . '/django/',
            ENT_QUOTES,
            'UTF-8'
        )
    );

    $app->tpl->setVar(
        'django_filemanager_url',
        'sites/plazapanel_filemanager.php?domain_id=' .
        (int)$site['domain_id'] .
        '&dir=django'
    );

    // The Shell Browser opens the same website files as the
    // File Manager, at the same website root. Link straight
    // to this website's first authorized SSH/SFTP account
    // when one exists, otherwise to the account list.
    require_once __DIR__ . '/plazapanel_shell_accounts.inc.php';

    $shell_url = 'sites/plazapanel_shell_files.php';

    foreach (pp_shell_authorized_accounts($app) as $account) {
        if ((int)$account['parent_domain_id'] === $id) {
            $shell_url .= '?shell_user_id=' .
                (int)$account['shell_user_id'];
            break;
        }
    }

    $app->tpl->setVar('django_shell_url', $shell_url);
}

$app->tpl->pparse();
