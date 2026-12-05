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
 * One file-access tab (see docs/file-access-harmonization.md):
 * the File Manager is the single file-access entry point.
 * Django Hosting and the Shell Browser are not separate tabs:
 * a Django website opens in the same File Manager at its
 * website root (with django/ visible), and an SSH/SFTP
 * account's files are the same website root, so a file
 * created over SFTP appears in the File Manager and the
 * other way around. The Django Hosting and Shell Browser
 * pages still exist but are not linked from the menu; their
 * cleanup is a separate step.
 *
 * Known limitations (see docs/file-manager-menu-registration.md):
 * - The Django Hosting approval flag is toggled on the
 *   (currently unlinked) Django Hosting page. Moving that
 *   approval control is a separate decision; file access
 *   itself needs no approval toggle.
 */

// PlazaPanel File Management: the File Manager only.
// One file-access tab; the pages themselves enforce
// ISPConfig record-level authorization.
$items = array();

$items[] = array( 'title'  => 'File Manager',
	'target'  => 'content',
	'link' => 'sites/plazapanel_filemanager.php',
	'html_id' => 'plazapanel_filemanager');

$module['nav'][] = array( 'title' => 'File Management',
	'open'  => 1,
	'items' => $items);

unset($items);

?>
