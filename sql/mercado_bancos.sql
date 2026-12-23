-- Estado del mercado por banco en UNA consulta (solo lectura), con market_ticks (barrido de 5 min) y ad_velocity (fast).
-- Uso: docker exec -i affinage-db-1 psql -U affinage -d affinage < sql/mercado_bancos.sql
-- VENTA = mejor precio en tab Comprar, tramo `t_venta`; RECOMPRA = mejor precio en tab Vender, tramo `t_recompra`.
-- neto = venta/recompra x (1-fee)^2 - 1, TOPE contra TOPE (tú no tienes que estar de 1.º; es el techo del margen).
-- Los promedios de 24 h y 7 d usan solo 07-21 h VET (de noche el libro está congelado). neto_3h NO filtra horas.
WITH par AS (SELECT 0.0025::numeric AS fee, 100000 AS t_venta, 5000 AS t_recompra),
pv AS (
  SELECT m.observed_at, m.method,
         MAX(m.best_price) FILTER (WHERE m.trade_type = 'BUY'  AND m.tier_bs = p.t_venta)    AS venta,
         MAX(m.best_price) FILTER (WHERE m.trade_type = 'SELL' AND m.tier_bs = p.t_recompra) AS recompra
  FROM market_ticks m, par p
  WHERE m.observed_at > now() - interval '7 days'
  GROUP BY m.observed_at, m.method
), sp AS (
  SELECT pv.*, (venta / recompra * (1 - p.fee) * (1 - p.fee) - 1) AS neto,
         EXTRACT(hour FROM observed_at AT TIME ZONE 'America/Caracas') BETWEEN 7 AND 21 AS horario
  FROM pv, par p WHERE venta IS NOT NULL AND recompra IS NOT NULL
), vel AS (
  SELECT v.method,
         SUM(v.consumed_usdt) FILTER (WHERE v.trade_type = 'BUY'  AND v.tier_bs = p.t_venta)
           / NULLIF(SUM(v.interval_s) FILTER (WHERE v.trade_type = 'BUY'  AND v.tier_bs = p.t_venta) / 3600, 0)    AS venta_usdt_h,
         SUM(v.consumed_usdt) FILTER (WHERE v.trade_type = 'SELL' AND v.tier_bs = p.t_recompra)
           / NULLIF(SUM(v.interval_s) FILTER (WHERE v.trade_type = 'SELL' AND v.tier_bs = p.t_recompra) / 3600, 0) AS recompra_usdt_h
  FROM ad_velocity v, par p
  WHERE v.source = 'fast' AND v.observed_at > now() - interval '2 hours'
  GROUP BY v.method
)
SELECT s.method AS banco,
       (ARRAY_AGG(s.venta ORDER BY s.observed_at DESC))[1]    AS venta_ahora,
       (ARRAY_AGG(s.recompra ORDER BY s.observed_at DESC))[1] AS recompra_ahora,
       ROUND((ARRAY_AGG(s.neto ORDER BY s.observed_at DESC))[1] * 100, 2) AS neto_ahora_pct,
       ROUND(AVG(s.neto) FILTER (WHERE s.observed_at > now() - interval '3 hours') * 100, 2) AS neto_3h_pct,
       ROUND(AVG(s.neto) FILTER (WHERE s.horario AND s.observed_at > now() - interval '24 hours') * 100, 2) AS neto_24h_pct,
       ROUND(AVG(s.neto) FILTER (WHERE s.horario) * 100, 2) AS neto_7d_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE s.horario AND s.neto > 0.005)
             / NULLIF(COUNT(*) FILTER (WHERE s.horario), 0), 0) AS pct_horario_neto_sobre_05,
       ROUND(((ARRAY_AGG(s.venta ORDER BY s.observed_at DESC))[1]
             / (ARRAY_AGG(s.venta ORDER BY s.observed_at) FILTER (WHERE s.observed_at > now() - interval '24 hours'))[1] - 1) * 100, 2) AS usdt_cambio_24h_pct,
       ROUND(MAX(v.venta_usdt_h), 0) AS venta_usdt_h_2h,
       ROUND(MAX(v.recompra_usdt_h), 0) AS recompra_usdt_h_2h
FROM sp s LEFT JOIN vel v ON v.method = s.method
GROUP BY s.method
ORDER BY neto_ahora_pct DESC;
