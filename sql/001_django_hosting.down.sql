-- PlazaPanel file manager: Django hosting approval flag.
-- DOWN migration. Removes the column added by 001_django_hosting.sql.
-- Run only when Django hosting is being removed entirely; dropping
-- the column discards every website's Django approval flag.
-- Idempotent on MariaDB (DROP COLUMN IF EXISTS).

ALTER TABLE web_domain
DROP COLUMN IF EXISTS plazapanel_django_enabled;
