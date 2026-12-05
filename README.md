# PlazaPanel File Manager

PlazaPanel is a downstream fork of ISPConfig 3.3.3p2: the panel keeps
tracking upstream releases, and PlazaPanel adds a modern theme, a
per-website file manager, Django hosting, and shell-account file
management on top. This repository records the file-manager half of
the fork. The theme lives in a separate repository
(`plazapanel-theme`); the two are released together as PlazaPanel.

## What this repository contains

- `opt/plazapanel/` — the file-manager workers, provisioners,
  reconcilers, and upload policy (Python and PHP). These run as
  per-website systemd socket services; the ISPConfig PHP worker
  (uid 1002) talks to them over Unix sockets, and each worker verifies
  its peer with `SO_PEERCRED` before reading any request.
- `usr/local/ispconfig/interface/web/sites/plazapanel_*.php` — the
  ISPConfig interface pages (file manager, Django hosting, shell
  accounts, shell browser) and their templates.
- `usr/local/ispconfig/interface/web/sites/lib/menu.d/plazapanel.menu.php`
  — the menu registration fragment. It uses ISPConfig's own `menu.d`
  extension mechanism, so no stock file is edited; the stock
  `module.conf.php` is byte-identical to upstream.
- `etc/systemd/system/plazapanel-reconcile.{service,timer}` — the
  reconciliation timer, which rebuilds the website registry and
  provisions missing units every minute.
- `systemd/generated/hosting/` — a recorded snapshot of the
  per-website units the provisioners generated in the hosting
  container. This is a record only: the deploy script regenerates
  units for each target from its own registry, and never installs
  these files.
- `sql/` — the database migration for the `web_domain` Django
  approval flag (`001_django_hosting.sql`, idempotent, with a DOWN
  script).
- `deploy/` — the release builder, the host-side deploy script, the
  in-target installer, and the end-to-end verification client.
- `MANIFEST.txt` — the whole-fork manifest (theme plus file manager),
  with a sha256 per file. The manifest records the fork as deployed;
  the release tarball ships a subset of it.

## Deploying

Build a release tarball from this repo, then deploy it from the LXD
host:

```sh
bash deploy/build_release.sh --name plazapanel-20261205
bash /root/plazapanel-deploy.sh --tarball /root/plazapanel-20261205.tar.gz --target hosting
```

The deploy script snapshots the target container first, dumps
`dbispconfig`, installs files from the tarball (never by hand or
scp), runs the migration idempotently, provisions units, restarts
only the affected services, and verifies end to end (socket list as
the ISPConfig user, `.php` upload refusal, unprivileged-user denial,
sites serving, login page). The default target is `hosting`; the
`panel` target requires the explicit `--target panel` flag and a
snapshot taken by the same run. Full procedure, rollback, and the
staged rollout plan are documented in
`plazapanel-docs/fork-git-manifest-deploy.md`.

## Protection against upstream updates

The fork is protected by three parts: an upstream watcher (polls the
ISPConfig release blog every six hours), this repository plus the
manifest (the record), and the deploy script (the re-apply step).
When upstream ships a new version, the update is applied in the
hosting container first, the PlazaPanel changes are re-applied from
here, the result is tested, and only then shipped as a PlazaPanel
update. Upstream is never applied without approval, and never
directly to the production container.

## Known limitations

- Shell-account gateway units are provisioned per pilot account, not
  by the reconcilers; a fresh install has no shell units until an
  account is provisioned.
- The `home/` directory of a site root is not reachable through the
  file manager yet (site roots are root-owned; the Django app homes
  under `home/<shelluser>/` need a separate permissions decision).
- The reconcile timer does not remove units for deleted websites.
- The menu fragment gates Django Hosting on administrator user IDs
  1 and 2, a hard-coded list carried over from the pilot.
