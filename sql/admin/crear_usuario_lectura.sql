-- Usuario de SOLO LECTURA para consultar Affinage desde la laptop (por túnel SSH).
-- Ejecutar UNA vez en el servidor, como dueño de la base:
--   docker exec -i affinage-db-1 psql -U affinage -d affinage < sql/admin/crear_usuario_lectura.sql
-- Después ponerle contraseña de forma INTERACTIVA (no queda en el historial ni en archivos):
--   docker exec -it affinage-db-1 psql -U affinage -d affinage -c "\password affinage_ro"
-- La protección es de PERMISOS (solo SELECT): puede crear vistas/tablas TEMPORALES
-- pero no puede escribir ni borrar nada en las tablas de Affinage.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'affinage_ro') THEN
    CREATE ROLE affinage_ro LOGIN CONNECTION LIMIT 3;
  END IF;
END
$$;
GRANT CONNECT ON DATABASE affinage TO affinage_ro;
GRANT USAGE ON SCHEMA public TO affinage_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO affinage_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO affinage_ro;
ALTER ROLE affinage_ro SET statement_timeout = '180s';
