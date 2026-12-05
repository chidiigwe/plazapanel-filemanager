<?php
/*
 * PlazaPanel menu entries for the Sites module.
 *
 * Registered through ISPConfig's menu.d extension mechanism
 * (interface/web/common.php: include_menu_dir_files()), which
 * capp.php and login/index.php call after loading the module's
 * stock module.conf.php and before storing the result in the
 * session. The side navigation is rendered from that session
 * copy, so these entries appear in the sidebar exactly like
 * the stock groups.
 *
 * Durability: this file is not shipped by upstream ISPConfig,
 * so an ISPConfig update that replaces module.conf.php cannot
 * remove these entries. The previous registration lived in
 * module.conf.php itself and was wiped by the 3.3.3p1 update.
 * No stock file is edited by this registration.
 *
 * Ordering: menu.d fragments are included after
 * module.conf.php, so the PlazaPanel groups appear after the
 * stock groups in the sidebar (previously they were first).
 * That is cosmetic; the dashboard quick link to the File
 * Manager is unchanged.
 *
 * Known limitations (see docs/file-manager-menu-registration.md):
 * - The Django Hosting entry is gated to hardcoded user IDs
 *   (admin userid 1, pilot user userid 2). A per-site/per-role
 *   flag is planned; permissions were not redesigned here.
 * - The Shell Browser entry is not pilot-gated: pilot
 *   scoping (in_pilot_workspace(), $pilot_allowed) is not
 *   enforced anywhere, so the entry is registered plainly and
 *   the page itself enforces ISPConfig record-level
 *   authorization for the selected SSH/SFTP account.
 */

// PlazaPanel File Management: File Manager + Shell Browser.
// Unconditional, as before: the pages themselves enforce
// ISPConfig record-level authorization.
$items = array();

$items[] = array( 'title'  => 'File Manager',
	'target'  => 'content',
	'link' => 'sites/plazapanel_filemanager.php',
	'html_id' => 'plazapanel_filemanager');

$items[] = array( 'title'  => 'Shell Browser',
	'target'  => 'content',
	'link' => 'sites/plazapanel_shell_files.php',
	'html_id' => 'plazapanel_shell_files');

$module['nav'][] = array( 'title' => 'File Management',
	'open'  => 1,
	'items' => $items);

unset($items);

// PlazaPanel Django Hosting - development pilot.
// Note: $userid from module.conf.php is not in scope inside
// include_menu_dir_files(), so the user ID is read here
// through the auth object instead.
$pp_userid = $app->auth->get_user_id();
if (
	($pp_userid == 1 && ($_SESSION['s']['user']['typ'] ?? '') === 'admin') ||
	($pp_userid == 2 && ($_SESSION['s']['user']['typ'] ?? '') === 'user')
) {
	$items = array();

	$items[] = array( 'title'  => 'Django Hosting',
		'target'  => 'content',
		'link' => 'sites/plazapanel_django.php',
		'html_id' => 'plazapanel_django');

	$module['nav'][] = array( 'title' => 'Django Hosting',
		'open'  => 1,
		'items' => $items);

	unset($items);
}
unset($pp_userid);

?>
