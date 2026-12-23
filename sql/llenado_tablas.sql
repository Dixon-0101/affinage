-- Estado de llenado de Affinage en UNA consulta (solo lectura).
-- Uso: docker exec -i affinage-db-1 psql -U affinage -d affinage < sql/llenado_tablas.sql
-- Parte 1: cada tabla (filas, tamaño, rango de fechas, última fila, filas de las últimas 24 h).
-- Parte 2: el rastreador rápido por banco en las últimas 24 h (¿está tracker2 vivo? ¿algún banco sin datos?).
-- "hace" grande en una fila = ese servicio dejó de escribir.
SELECT * FROM (
  SELECT 1 AS o, 'market_ticks' AS etiqueta, COUNT(*) AS filas,
         pg_size_pretty(pg_total_relation_size('market_ticks')) AS tamano,
         (MIN(observed_at) AT TIME ZONE 'America/Caracas')::timestamp(0) AS desde,
         (MAX(observed_at) AT TIME ZONE 'America/Caracas')::timestamp(0) AS ultima,
         date_trunc('second', now() - MAX(observed_at)) AS hace,
         COUNT(*) FILTER (WHERE observed_at > now() - interval '24 hours') AS filas_24h
  FROM market_ticks
  UNION ALL
  SELECT 2, 'ad_snapshots', COUNT(*), pg_size_pretty(pg_total_relation_size('ad_snapshots')),
         (MIN(observed_at) AT TIME ZONE 'America/Caracas')::timestamp(0),
         (MAX(observed_at) AT TIME ZONE 'America/Caracas')::timestamp(0),
         date_trunc('second', now() - MAX(observed_at)),
         COUNT(*) FILTER (WHERE observed_at > now() - interval '24 hours')
  FROM ad_snapshots
  UNION ALL
  SELECT 3, 'ad_velocity', COUNT(*), pg_size_pretty(pg_total_relation_size('ad_velocity')),
         (MIN(observed_at) AT TIME ZONE 'America/Caracas')::timestamp(0),
         (MAX(observed_at) AT TIME ZONE 'America/Caracas')::timestamp(0),
         date_trunc('second', now() - MAX(observed_at)),
         COUNT(*) FILTER (WHERE observed_at > now() - interval '24 hours')
  FROM ad_velocity
  UNION ALL
  SELECT 4, '  fast · ' || method, COUNT(*), NULL,
         (MIN(observed_at) AT TIME ZONE 'America/Caracas')::timestamp(0),
         (MAX(observed_at) AT TIME ZONE 'America/Caracas')::timestamp(0),
         date_trunc('second', now() - MAX(observed_at)),
         COUNT(*)
  FROM ad_snapshots WHERE source = 'fast' AND observed_at > now() - interval '24 hours'
  GROUP BY method
) t ORDER BY o, etiqueta;
