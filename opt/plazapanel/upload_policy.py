#!/usr/bin/env python3
"""PlazaPanel executable-upload policy (Blocker 3).

Grounding: the igwe.ca vhost executes ``.php[345]`` under the public
web/ docroot (FilesMatch -> php-fcgi / proxy fcgi) and disables CGI
and SSI there (Options -ExecCGI -Includes). A ``.php`` file placed
under web/ would therefore execute. The sets below are defense in
depth around that proven fact:

* ALWAYS_BLOCKED -- PHP-family extensions. Blocked on upload and
  extract everywhere, and on rename/move that would introduce one,
  because there is no legitimate file-manager use for uploading PHP
  code (create/edit already forbid .php), and a .php file is only
  ever one configuration change away from executing.
* WEB_BLOCKED -- other script extensions. Blocked only inside the
  public web/ docroot, where the web server could execute them.
  They stay allowed outside web/. .py used to be in this set, but
  the user decided (Dec 6, 2026) that Python files may go anywhere
  the user wants to put them -- including web/, where Django
  projects are sometimes deployed -- so .py is no longer blocked
  anywhere. .cgi, .pl and .sh stay blocked inside web/.

Site-root rule (toolbar fix, Dec 2026): the site root itself is
not the docroot -- the vhost DocumentRoot is web/, PHP executes
only under web/ (FilesMatch -> php-fcgi), and the Django WSGI
application serves only its configured wsgi.py, so no file placed
at the site root can execute through the web server. Uploads and
extracts at the site root therefore use the same path-aware rule:
WEB_BLOCKED extensions are refused when the target directory is
inside web/ and allowed at the root, in django/, and in other
site-root folders. The check is path-aware, not socket-aware: a
worker rooted at the site root still refuses a .sh whose target
directory is web/, and a worker rooted at web/ refuses every
WEB_BLOCKED extension whatever directory it is given.

Note: .py files already live under some web/ trees (e.g. a Django
project deployed under web/regina), and NEW .py uploads/extracts
into web/ are allowed as well, per the user's Dec 6, 2026 decision.
"""

from pathlib import Path

ALWAYS_BLOCKED = frozenset({
    ".php", ".php3", ".php4", ".php5", ".php7", ".php8",
    ".phtml", ".phar",
})

WEB_BLOCKED = frozenset({
    ".cgi", ".pl", ".sh",
})


class BlockedExecutableError(ValueError):
    """An upload/extract/rename would place executable code where it could run."""


def extension_of(filename):
    """Final extension of a file name, lower-cased ('' when none).

    A leading-dot name such as '.php' is itself the extension.
    """
    lower = filename.lower()
    if "." not in lower:
        return ""
    if lower.startswith(".") and lower.count(".") == 1:
        return lower
    return "." + lower.rsplit(".", 1)[1]


def blocked_extension(filename, public_web):
    """Blocked extension of filename, or None when it may be placed.

    PHP-family extensions are blocked everywhere; other script
    extensions only inside the public web docroot.
    """
    ext = extension_of(filename)
    if ext in ALWAYS_BLOCKED:
        return ext
    if public_web and ext in WEB_BLOCKED:
        return ext
    return None


def check_filename(filename, public_web):
    """Raise BlockedExecutableError when filename may not be placed here."""
    ext = blocked_extension(filename, public_web)
    if ext is not None:
        if public_web:
            raise BlockedExecutableError(
                f"Executable file type '{ext}' is not allowed "
                "in the public web directory."
            )
        raise BlockedExecutableError(
            f"Executable file type '{ext}' is not allowed."
        )


def is_public_web_root(root):
    """True when root is a public web docroot (a directory named 'web').

    Matches the convention in site_extract_zip.set_public_permissions.
    Upload/extract workers are rooted either at web/ or at a django/
    workspace, so the directory name alone discriminates them.
    """
    return Path(root).name == "web"


def is_web_directory(directory):
    """True when a site-root-relative directory is inside web/."""
    return directory == "web" or directory.startswith("web/")
