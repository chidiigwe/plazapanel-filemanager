<?php
/*
 * PlazaPanel SSH/SFTP Account Resolver
 *
 * System-wide account discovery and authorization.
 *
 * ISPConfig remains responsible for:
 * - Website creation
 * - SSH/SFTP account creation
 * - Unix users and groups
 * - Home directories
 * - Account activation and deactivation
 *
 * This module does not modify ISPConfig accounts.
 */

if (!isset($app)) {
    http_response_code(403);
    exit;
}

/**
 * Return SSH/SFTP accounts authorized for the
 * currently authenticated ISPConfig user.
 */
function pp_shell_authorized_accounts($app)
{
    $app->auth->check_module_permissions('sites');
    $app->uses('tform');

    $shell_auth = $app->tform->getAuthSQL(
        'r',
        'shell_user'
    );

    $website_auth = $app->tform->getAuthSQL(
        'r',
        'web_domain'
    );

    $sql = "
        SELECT
            shell_user.shell_user_id,
            shell_user.username,
            shell_user.parent_domain_id,
            shell_user.server_id,
            web_domain.domain,
            web_domain.system_user,
            web_domain.document_root
        FROM shell_user
        INNER JOIN web_domain
          ON web_domain.domain_id =
             shell_user.parent_domain_id
        WHERE shell_user.active = 'y'
          AND web_domain.active = 'y'
          AND web_domain.type = 'vhost'
          AND web_domain.parent_domain_id = 0
          AND shell_user.server_id =
              web_domain.server_id
          AND $shell_auth
          AND $website_auth
        ORDER BY
            web_domain.domain,
            shell_user.username
    ";

    $records = $app->db->queryAllRecords($sql);

    return is_array($records) ? $records : array();
}

/**
 * Resolve one SSH account from the authorized list.
 *
 * Never trust a username, filesystem path or
 * home directory supplied by the browser.
 */
function pp_shell_resolve_account($app, $account_id)
{
    $id = filter_var(
        $account_id,
        FILTER_VALIDATE_INT,
        array(
            'options' => array(
                'min_range' => 1
            )
        )
    );

    if ($id === false || $id === null) {
        return null;
    }

    foreach (pp_shell_authorized_accounts($app) as $account) {
        if ((int)$account['shell_user_id'] === (int)$id) {
            return $account;
        }
    }

    return null;
}
