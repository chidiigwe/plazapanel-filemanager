<?php
// Tests for the PlazaPanel upload helpers in
// plazapanel_filemanager.php (folder upload support).
//
// The helpers are extracted from the LIVE PHP file between the
// plazapanel_upload_helpers markers and evaluated here, so these
// tests exercise the deployed code, not a copy.
//
// Run inside the hosting container:
//     php /opt/plazapanel/tests/test_php_upload_helpers.php

$live = '/usr/local/ispconfig/interface/web/sites/plazapanel_filemanager.php';
$source = file_get_contents($live);
if ($source === false) {
    fwrite(STDERR, "cannot read live file manager\n");
    exit(2);
}

$start = strpos($source, '// BEGIN plazapanel_upload_helpers');
$end = strpos($source, '// END plazapanel_upload_helpers');
if ($start === false || $end === false || $end <= $start) {
    fwrite(STDERR, "helper markers not found in live file\n");
    exit(2);
}

$helpers = substr($source, $start, $end - $start);
// Strip the marker lines themselves; the block holds only
// function definitions, so evaluating it is safe.
$helpers = preg_replace(
    '/\/\/ BEGIN plazapanel_upload_helpers/',
    '',
    $helpers
);
eval($helpers);

$failures = 0;

function check($label, $actual, $expected) {
    global $failures;
    if ($actual !== $expected) {
        $failures++;
        echo "FAIL $label: got " . var_export($actual, true)
            . ", want " . var_export($expected, true) . "\n";
    } else {
        echo "ok $label\n";
    }
}

// --- relative path validation ---
check('empty path', plazapanel_validate_relative_path(''), array());
check(
    'nested path',
    plazapanel_validate_relative_path('photos/sub'),
    array('photos', 'sub')
);
check('single folder', plazapanel_validate_relative_path('photos'), array('photos'));
check('dotdot', plazapanel_validate_relative_path('../escape'), false);
check('dotdot nested', plazapanel_validate_relative_path('a/../../escape'), false);
check('dot', plazapanel_validate_relative_path('a/./b'), false);
check('absolute', plazapanel_validate_relative_path('/abs'), false);
check('trailing slash', plazapanel_validate_relative_path('a/b/'), false);
check('double slash', plazapanel_validate_relative_path('a//b'), false);
check('backslash', plazapanel_validate_relative_path('a\\b'), false);
check('long component', plazapanel_validate_relative_path(str_repeat('x', 256)), false);
check('non-string', plazapanel_validate_relative_path(null), false);
check('long path', plazapanel_validate_relative_path(str_repeat('a/', 1100) . 'b'), false);

// --- policy mirror (must match upload_policy.py) ---
check('php everywhere', plazapanel_blocked_upload_extension('evil.php', false), '.php');
check('php in web', plazapanel_blocked_upload_extension('evil.php', true), '.php');
check('upper php', plazapanel_blocked_upload_extension('EVIL.PHP', false), '.php');
check('phtml', plazapanel_blocked_upload_extension('x.phtml', false), '.phtml');
check('phar', plazapanel_blocked_upload_extension('x.phar', false), '.phar');
check('py outside web', plazapanel_blocked_upload_extension('script.py', false), null);
check('py in web', plazapanel_blocked_upload_extension('script.py', true), '.py');
check('sh in web', plazapanel_blocked_upload_extension('run.sh', true), '.sh');
check('sh outside web', plazapanel_blocked_upload_extension('run.sh', false), null);
check('cgi in web', plazapanel_blocked_upload_extension('a.cgi', true), '.cgi');
check('pl in web', plazapanel_blocked_upload_extension('a.pl', true), '.pl');
check('txt anywhere', plazapanel_blocked_upload_extension('notes.txt', true), null);
check('no extension', plazapanel_blocked_upload_extension('README', true), null);
check('htaccess', plazapanel_blocked_upload_extension('.htaccess', false), null);
check('tar.gz', plazapanel_blocked_upload_extension('archive.tar.gz', true), null);
check('double ext php', plazapanel_blocked_upload_extension('photo.jpg.php', false), '.php');

echo $failures === 0 ? "ALL PHP UPLOAD HELPER TESTS PASSED\n" : "$failures FAILURES\n";
exit($failures === 0 ? 0 : 1);
