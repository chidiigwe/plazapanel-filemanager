-- PlazaPanel file manager: Django hosting approval flag.
-- UP migration. Idempotent: safe to run more than once
-- (MariaDB 10.0.2 and later support ADD COLUMN IF NOT EXISTS).
-- The deploy script also checks INFORMATION_SCHEMA first and skips
-- the ALTER entirely when the column already exists, so this file is
-- safe on MariaDB and on MySQL releases without IF NOT EXISTS.
-- Default: disabled ('n'); an administrator enables Django hosting
-- per website.

ALTER TABLE web_domain
ADD COLUMN IF NOT EXISTS plazapanel_django_enabled
ENUM('n','y') NOT NULL DEFAULT 'n';
