-- Patrones del mercado de la semana (solo lectura): market_ticks (barrido de 5 min, 7 bancos) y ad_velocity (barrido).
-- Uso: ./psql_local.sh -f sql/patrones_semana.sql        (con el túnel abierto)
-- neto = venta(100k)/recompra(5k) x 0,9975^2 - 1, TOPE contra TOPE (techo del margen; comisión 0,25 %/lado sin verificar).
-- Solo 07-21 h VET salvo la parte 2, que muestra todas las horas. Desde el 02-nov (el 01-nov está incompleto).
-- El volumen es un PISO y viene del barrido (ve ~1/3-1/2 de lo real): sirve para comparar días y horas entre sí, no como cifra absoluta.

\echo '=== 1. Por día: USDT (venta, prom. 07-21 h), cambio vs el día anterior y margen neto por banco (%)'
WITH pv AS (
  SELECT observed_at, method,
         MAX(best_price) FILTER (WHERE trade_type='BUY'  AND tier_bs=100000) AS venta,
         MAX(best_price) FILTER (WHERE trade_type='SELL' AND tier_bs=5000)   AS recompra
  FROM market_ticks WHERE observed_at >= '2026-11-02 04:00+00' GROUP BY 1,2
), sp AS (
  SELECT method, venta, observed_at AT TIME ZONE 'America/Caracas' AS t,
         venta/recompra*0.9975*0.9975-1 AS neto
  FROM pv WHERE venta IS NOT NULL AND recompra IS NOT NULL
    AND EXTRACT(hour FROM observed_at AT TIME ZONE 'America/Caracas') BETWEEN 7 AND 21
), d AS (
  SELECT t::date AS dia, EXTRACT(isodow FROM t)::int AS dsem, AVG(venta) AS usdt,
    AVG(neto) FILTER (WHERE method='Bancamiga')*100 AS bancamiga,
    AVG(neto) FILTER (WHERE method='BNCBancoNacional')*100 AS bnc,
    AVG(neto) FILTER (WHERE method='PagoMovil')*100 AS pagomovil,
    AVG(neto) FILTER (WHERE method='Provincial')*100 AS provincial,
    AVG(neto) FILTER (WHERE method='Mercantil')*100 AS mercantil,
    AVG(neto) FILTER (WHERE method='Banesco')*100 AS banesco,
    AVG(neto) FILTER (WHERE method='BancoDeVenezuela')*100 AS bdv
  FROM sp GROUP BY 1, 2
)
SELECT dia, dsem AS dsem_1lun, ROUND(usdt, 1) AS usdt_venta_prom,
       ROUND((usdt / LAG(usdt) OVER (ORDER BY dia) - 1) * 100, 2) AS cambio_dia_pct,
       ROUND(bancamiga, 2) AS bancamiga, ROUND(bnc, 2) AS bnc, ROUND(pagomovil, 2) AS pagomovil,
       ROUND(provincial, 2) AS provincial, ROUND(mercantil, 2) AS mercantil,
       ROUND(banesco, 2) AS banesco, ROUND(bdv, 2) AS bdv
FROM d ORDER BY dia;

\echo
\echo '=== 2. Por hora del día (promedio de la semana, hora VET): margen neto tope-tope (%)'
WITH pv AS (
  SELECT observed_at, method,
         MAX(best_price) FILTER (WHERE trade_type='BUY'  AND tier_bs=100000) AS venta,
         MAX(best_price) FILTER (WHERE trade_type='SELL' AND tier_bs=5000)   AS recompra
  FROM market_ticks WHERE observed_at >= '2026-11-02 04:00+00' GROUP BY 1,2
), sp AS (
  SELECT method, EXTRACT(hour FROM observed_at AT TIME ZONE 'America/Caracas')::int AS hora,
         venta/recompra*0.9975*0.9975-1 AS neto
  FROM pv WHERE venta IS NOT NULL AND recompra IS NOT NULL
)
SELECT hora,
  ROUND(AVG(neto) FILTER (WHERE method='Bancamiga')*100, 2) AS bancamiga,
  ROUND(AVG(neto) FILTER (WHERE method='BNCBancoNacional')*100, 2) AS bnc,
  ROUND(AVG(neto) FILTER (WHERE method='PagoMovil')*100, 2) AS pagomovil,
  ROUND(AVG(neto) FILTER (WHERE method='Provincial')*100, 2) AS provincial,
  ROUND(AVG(neto) FILTER (WHERE method='Banesco')*100, 2) AS banesco,
  ROUND(AVG(neto) FILTER (WHERE method='BancoDeVenezuela')*100, 2) AS bdv
FROM sp WHERE hora BETWEEN 6 AND 23 GROUP BY hora ORDER BY hora;

\echo
\echo '=== 3. Volumen consumido por día (barrido, miles de USDT, 07-21 h): total y Bancamiga / BNC'
SELECT (observed_at AT TIME ZONE 'America/Caracas')::date AS dia,
  ROUND(SUM(consumed_usdt) FILTER (WHERE trade_type='BUY'  AND tier_bs=100000)/1000, 0) AS venta_100k_miles,
  ROUND(SUM(consumed_usdt) FILTER (WHERE trade_type='SELL' AND tier_bs=5000)/1000, 0)   AS recompra_5k_miles,
  ROUND(SUM(consumed_usdt) FILTER (WHERE trade_type='BUY'  AND tier_bs=100000 AND method='Bancamiga')/1000, 0) AS venta_bancamiga,
  ROUND(SUM(consumed_usdt) FILTER (WHERE trade_type='SELL' AND tier_bs=5000   AND method='Bancamiga')/1000, 0) AS recompra_bancamiga,
  ROUND(SUM(consumed_usdt) FILTER (WHERE trade_type='BUY'  AND tier_bs=100000 AND method='BNCBancoNacional')/1000, 0) AS venta_bnc,
  ROUND(SUM(consumed_usdt) FILTER (WHERE trade_type='SELL' AND tier_bs=5000   AND method='BNCBancoNacional')/1000, 0) AS recompra_bnc
FROM ad_velocity
WHERE source = 'sweep' AND observed_at >= '2026-11-02 04:00+00'
  AND EXTRACT(hour FROM observed_at AT TIME ZONE 'America/Caracas') BETWEEN 7 AND 21
GROUP BY 1 ORDER BY 1;
