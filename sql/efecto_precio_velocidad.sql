-- 3) Efecto del precio: cuánto vende un anuncio según qué tan lejos del mejor precio está (todo el mercado).
-- Uso: docker exec -i affinage-db-1 psql -U affinage -d affinage < sql/efecto_precio_velocidad.sql
-- Libro de `banco`: VENTA (tab Comprar) en el tramo de 100k Bs, RECOMPRA (tab Vender) en el de 5k Bs. Fuente fast (1 min).
-- Solo anuncios con inventario >= min_inv_usdt (un anuncio casi vacío no puede vender aunque esté primero).
-- usdt_h_por_anuncio = USDT consumidos por hora por cada anuncio en ese tramo de distancia. Piso. 07-21 h VET.
WITH params AS (SELECT 3 AS days, 'BNCBancoNacional'::text AS banco, 100::numeric AS min_inv_usdt,
                       100000 AS tier_venta, 5000 AS tier_recompra),
b AS (
  SELECT a.observed_at, a.trade_type, a.adv_no, a.price, a.surplus_usdt,
         LEAD(a.price) OVER w AS np, LEAD(a.surplus_usdt) OVER w AS ns,
         EXTRACT(EPOCH FROM LEAD(a.observed_at) OVER w - a.observed_at) AS dt,
         CASE a.trade_type WHEN 'BUY' THEN MIN(a.price) OVER f ELSE MAX(a.price) OVER f END AS tope
  FROM ad_snapshots a, params p
  WHERE a.source = 'fast' AND a.method = p.banco AND a.observed_at > now() - p.days * interval '1 day'
    AND EXTRACT(hour FROM a.observed_at AT TIME ZONE 'America/Caracas') BETWEEN 7 AND 21
    AND ('|' || a.tiers_seen || '|') LIKE '%|' || (CASE a.trade_type WHEN 'BUY' THEN p.tier_venta ELSE p.tier_recompra END) || '|%'
  WINDOW w AS (PARTITION BY a.adv_no ORDER BY a.observed_at),
         f AS (PARTITION BY a.observed_at, a.trade_type)
), x AS (
  SELECT trade_type, dt,
         CASE WHEN trade_type = 'BUY' THEN price / tope - 1 ELSE 1 - price / tope END AS dist,
         CASE WHEN np = price AND surplus_usdt > ns THEN surplus_usdt - ns ELSE 0 END AS cons
  FROM b, params p
  WHERE dt IS NOT NULL AND dt <= 150 AND surplus_usdt >= p.min_inv_usdt
)
SELECT CASE trade_type WHEN 'BUY' THEN 'VENTA' ELSE 'RECOMPRA' END AS pierna,
       CASE WHEN dist <= 0.00001 THEN '1) en el tope'
            WHEN dist <= 0.0015 THEN '2) 0 – 0,15 %'
            WHEN dist <= 0.003 THEN '3) 0,15 – 0,30 %'
            WHEN dist <= 0.006 THEN '4) 0,30 – 0,60 %'
            WHEN dist <= 0.010 THEN '5) 0,60 – 1,00 %'
            ELSE '6) > 1,00 %' END AS distancia_al_tope,
       ROUND(SUM(dt) / 3600, 1) AS anuncio_horas,
       ROUND(SUM(cons), 0) AS usdt_consumidos,
       ROUND(SUM(cons) / NULLIF(SUM(dt) / 3600, 0), 1) AS usdt_h_por_anuncio
FROM x GROUP BY 1, 2 ORDER BY 1, 2;
