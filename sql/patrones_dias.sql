-- Patrones por día y por hora (solo lectura): ¿cuándo sube el USDT, cuándo hay más flujo, fin de semana vs semana?
-- Uso: ./psql_local.sh -f sql/patrones_dias.sql        (con el túnel abierto)
-- Precio de referencia: tope de VENTA de USDT en Banesco, tramo 20k (trade_type='SELL' = anuncios que venden USDT; lo que
-- pagarías al recomprar). Es el banco con más flujo y la serie más estable. Desde el 02-nov 00:00 VET.
-- Días completos solamente: excluye el día en curso.

\set desde '2026-11-02 04:00+00'

\echo '=== A. Precio por hora (Banesco 20k, tope de venta): cambio medio vs la hora anterior (%), entre semana vs fin de semana'
WITH h AS (
  SELECT date_trunc('hour', observed_at AT TIME ZONE 'America/Caracas') AS hora_vet, AVG(best_price) AS p
  FROM market_ticks
  WHERE method = 'Banesco' AND trade_type = 'SELL' AND tier_bs = 20000 AND best_price IS NOT NULL
    AND observed_at >= :'desde'
    AND (observed_at AT TIME ZONE 'America/Caracas')::date < (now() AT TIME ZONE 'America/Caracas')::date
  GROUP BY 1
), c AS (
  SELECT hora_vet, EXTRACT(hour FROM hora_vet)::int AS hora, EXTRACT(isodow FROM hora_vet)::int AS dsem,
         (p / LAG(p) OVER (ORDER BY hora_vet) - 1) * 100 AS cambio
  FROM h
)
SELECT hora,
  ROUND(AVG(cambio) FILTER (WHERE dsem <= 5), 3) AS lun_vie,
  ROUND(AVG(cambio) FILTER (WHERE dsem >= 6), 3) AS sab_dom,
  ROUND(AVG(cambio), 3) AS todos,
  COUNT(*) FILTER (WHERE cambio > 0) AS horas_sube, COUNT(*) FILTER (WHERE cambio < 0) AS horas_baja
FROM c WHERE cambio IS NOT NULL GROUP BY hora ORDER BY hora;

\echo
\echo '=== B. Por día: apertura (07 h), cierre (21 h), cambio de DÍA (07→21) y de NOCHE (21 h anterior → 07), en %'
WITH h AS (
  SELECT (observed_at AT TIME ZONE 'America/Caracas')::date AS dia,
         EXTRACT(hour FROM observed_at AT TIME ZONE 'America/Caracas')::int AS hora, AVG(best_price) AS p
  FROM market_ticks
  WHERE method = 'Banesco' AND trade_type = 'SELL' AND tier_bs = 20000 AND best_price IS NOT NULL
    AND observed_at >= :'desde'
  GROUP BY 1, 2
), d AS (
  SELECT dia, MAX(p) FILTER (WHERE hora = 7) AS abre, MAX(p) FILTER (WHERE hora = 21) AS cierra,
         MAX(p) - MIN(p) AS rango
  FROM h WHERE hora BETWEEN 7 AND 21 GROUP BY dia
)
SELECT dia, to_char(dia, 'Dy') AS dsem, ROUND(abre, 2) AS abre_07, ROUND(cierra, 2) AS cierra_21,
       ROUND((cierra / abre - 1) * 100, 2) AS dia_pct,
       ROUND((abre / LAG(cierra) OVER (ORDER BY dia) - 1) * 100, 2) AS noche_pct,
       ROUND(rango / abre * 100, 2) AS rango_pct
FROM d ORDER BY dia;

\echo
\echo '=== C. Flujo por hora (barrido, USDT consumidos por hora y por día, todos los bancos): venta 100k y recompra 5k'
SELECT EXTRACT(hour FROM observed_at AT TIME ZONE 'America/Caracas')::int AS hora,
  ROUND(SUM(consumed_usdt) FILTER (WHERE trade_type='BUY' AND tier_bs=100000
        AND EXTRACT(isodow FROM observed_at AT TIME ZONE 'America/Caracas') <= 5) / 9 / 1000, 1) AS venta_lv_miles,
  ROUND(SUM(consumed_usdt) FILTER (WHERE trade_type='BUY' AND tier_bs=100000
        AND EXTRACT(isodow FROM observed_at AT TIME ZONE 'America/Caracas') >= 6) / 4 / 1000, 1) AS venta_sd_miles,
  ROUND(SUM(consumed_usdt) FILTER (WHERE trade_type='SELL' AND tier_bs=5000
        AND EXTRACT(isodow FROM observed_at AT TIME ZONE 'America/Caracas') <= 5) / 9 / 1000, 1) AS recompra_lv_miles,
  ROUND(SUM(consumed_usdt) FILTER (WHERE trade_type='SELL' AND tier_bs=5000
        AND EXTRACT(isodow FROM observed_at AT TIME ZONE 'America/Caracas') >= 6) / 4 / 1000, 1) AS recompra_sd_miles
FROM ad_velocity
WHERE source = 'sweep' AND observed_at >= '2026-11-03 04:00+00' AND observed_at < '2026-11-16 04:00+00'
GROUP BY 1 ORDER BY 1;
-- Divisores: 3–15 nov = 13 días → 9 de lunes a viernes (3,4,5,6,9,10,11,12,13) y 4 de fin de semana (7,8,14,15). Ajustar al re-correr.
