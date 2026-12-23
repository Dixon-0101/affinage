-- Velocidad por anuncio según el TRAMO (mínimo del anuncio) y el PUESTO en el libro. Solo lectura, fuente fast, 07-21 h VET.
-- Uso: ./psql_local.sh -f sql/velocidad_tramo_puesto.sql        (cambia el banco en `params`)
-- Cada anuncio se evalúa en el libro del tramo de rastreo que le corresponde por su mínimo:
--   min <= 5.000 -> libro de 5k;  5k < min <= 20k -> libro de 20k;  20k < min <= 100k -> libro de 100k.
-- (Anuncios con mínimo > 100.000 Bs no se rastrean en fast: quedan fuera.) Puesto = lugar entre TODOS los anuncios visibles en ese libro.
-- usdt_h_por_anuncio = USDT consumidos por hora por anuncio. PISO.
-- Solo anuncios con inventario entre min_inv_usdt y max_inv_usdt (por defecto 100-1.000 USDT: comparables a un capital de ~500).
-- Sin ese tope los números los dominan anuncios gigantes (decenas de miles de USDT) y no sirven para planificar.
-- Un anuncio multibanco recibe flujo de varios libros a la vez.
WITH params AS (SELECT 3 AS days, 'Bancamiga'::text AS banco, 100::numeric AS min_inv_usdt, 1000::numeric AS max_inv_usdt),
tiers(tier) AS (VALUES (5000), (20000), (100000)),
libro AS (
  SELECT a.observed_at, a.trade_type, a.adv_no, t.tier, a.price, a.surplus_usdt, a.min_bs,
         RANK() OVER (PARTITION BY a.observed_at, a.trade_type, t.tier
                      ORDER BY CASE a.trade_type WHEN 'BUY' THEN a.price ELSE -a.price END) AS puesto
  FROM ad_snapshots a
  CROSS JOIN tiers t
  CROSS JOIN params p
  WHERE a.source = 'fast' AND a.method = p.banco
    AND a.observed_at > now() - p.days * interval '1 day'
    AND EXTRACT(hour FROM a.observed_at AT TIME ZONE 'America/Caracas') BETWEEN 7 AND 21
    AND ('|' || a.tiers_seen || '|') LIKE '%|' || t.tier || '|%'
), propio AS (
  SELECT l.*, LEAD(price) OVER w AS np, LEAD(surplus_usdt) OVER w AS ns,
         EXTRACT(EPOCH FROM LEAD(observed_at) OVER w - observed_at) AS dt
  FROM libro l
  WHERE l.tier = CASE WHEN l.min_bs <= 5000 THEN 5000 WHEN l.min_bs <= 20000 THEN 20000 ELSE 100000 END
  WINDOW w AS (PARTITION BY l.adv_no ORDER BY l.observed_at)
), x AS (
  SELECT trade_type, min_bs, puesto, dt,
         CASE WHEN np = price AND surplus_usdt > ns THEN surplus_usdt - ns ELSE 0 END AS cons
  FROM propio, params p
  WHERE dt IS NOT NULL AND dt <= 150 AND surplus_usdt BETWEEN p.min_inv_usdt AND p.max_inv_usdt
)
SELECT CASE trade_type WHEN 'BUY' THEN 'VENTA' ELSE 'RECOMPRA' END AS pierna,
       CASE WHEN min_bs <= 5000 THEN '1) min <= 5k'
            WHEN min_bs <= 20000 THEN '2) min 5k-20k'
            WHEN min_bs <= 50000 THEN '3) min 20k-50k'
            ELSE '4) min 50k-100k' END AS tramo_minimo,
       CASE WHEN puesto = 1 THEN 'a) puesto 1'
            WHEN puesto <= 3 THEN 'b) puesto 2-3'
            WHEN puesto <= 6 THEN 'c) puesto 4-6'
            WHEN puesto <= 10 THEN 'd) puesto 7-10'
            WHEN puesto <= 20 THEN 'e) puesto 11-20'
            ELSE 'f) puesto 21+' END AS puesto_en_libro,
       ROUND(SUM(dt) / 3600, 1) AS anuncio_horas,
       ROUND(SUM(cons), 0) AS usdt_consumidos,
       ROUND(SUM(cons) / NULLIF(SUM(dt) / 3600, 0), 0) AS usdt_h_por_anuncio
FROM x GROUP BY 1, 2, 3
HAVING SUM(dt) / 3600 >= 2
ORDER BY 1 DESC, 2, 3;
