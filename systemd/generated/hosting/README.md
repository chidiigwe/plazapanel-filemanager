# Generated units — record only

The files in this directory are a recorded snapshot of the systemd
units the PlazaPanel provisioners generated in the hosting container
at the time of the snapshot. They exist so the deployed state can be
audited and compared with what the provisioners generate later.

They are never installed by the deploy script. On any target, units
are generated for that target's own websites by the provisioners
(`provision_file_sockets.py`, `provision_standard_sites.py`,
`provision_web_extract_sockets.py`, and the Django provisioners),
driven by the registry that `build_registry.php` builds from that
target's own `dbispconfig`. Copying these files to another container
would install units for the wrong websites.
