"""Create the test ZIP fixtures for the live socket suite.

Runs as web2 inside hosting (the workers require web2-owned files).
Creates, under web/plazapanel-live-tests/socket-tests and the Django
equivalent:

- lt-clean.zip -- hello.txt + nested/inner.txt (extracts cleanly)
- lt-php.zip   -- evil.php (must be refused by the extract policy)

Removes nothing else. Run by test_live_sockets.setUpClass.
"""

import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from live_test_config import DJANGO_SCRATCH, PREFIX, WEB_SCRATCH


def build(path, entries):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)


def main():
    for scratch in (WEB_SCRATCH, DJANGO_SCRATCH):
        directory = os.path.join(scratch, "socket-tests")
        os.makedirs(directory, exist_ok=True)
        build(os.path.join(directory, PREFIX + "clean.zip"), {
            "hello.txt": b"hello from the live extract test\n",
            "nested/inner.txt": b"inner\n",
        })
        build(os.path.join(directory, PREFIX + "php.zip"), {
            "evil.php": b"<?php echo 'must not extract'; ?>\n",
            "ok.txt": b"ok\n",
        })
    print("fixtures created")


if __name__ == "__main__":
    main()
