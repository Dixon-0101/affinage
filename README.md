# Affinage — Memoria del order book P2P

**Español** · [English](README.en.md)

Recolector 24/7 del order book **público** de Binance (USDT/VES). Guarda, por **banco × pestaña (Comprar/Vender) × tramo de monto**, el precio del libro y **qué tan rápido se está moviendo**, para análisis táctico (precio/spread/velocidad en vivo) y estadístico (estacionalidad por día, hora, etc.).

Lee solo datos **públicos** (`c2c/adv/search`, sin autenticación): no opera ni toca cuentas, no accede a chats ni a datos privados de usuarios. Los anuncios visibles incluyen el apodo público que Binance muestra en su buscador; el análisis incluido es agregado por mercado, banco y tramo. Hace las consultas a ritmo moderado para no abusar del endpoint.

## Componentes

| servicio | comando | intervalo | bancos | guarda |
|---|---|---|---|---|
| `collector` | `collect` | 5 min | los 7 configurados | ticks + anuncios + velocidad (`source=sweep`) |
| `tracker` | `track` | 1 min | Banesco, BDV, BNC, Bancamiga (tramos 5k/20k/100k) | anuncios + velocidad fina (`source=fast`) |
| `tracker2` | `track` | 1 min | Mercantil, Provincial, Pago Móvil (tramos 5k/20k/100k) | ídem (`source=fast`) |

Cada tramo se consulta con el libro **ya filtrado por ese monto** (`transAmount`), igual que la web al escribir un monto.

## Modelo de datos

**`market_ticks`** — resumen del libro por sondeo × banco × pestaña × tramo (solo el barrido). Se conserva siempre.

| campo | qué es |
|---|---|
| `best_price` | mejor precio que acepta el tramo |
| `vwap` | precio promedio ponderado para llenar el tramo |
| `depth_usdt` | USDT disponibles en anuncios que aceptan el tramo |
| `n_ads` | nº de anuncios que aceptan el tramo |

**`ad_snapshots`** — cada anuncio visto en cada sondeo (`adv_no`, precio, inventario, límites, `tiers_seen`). Crudo y pesado; se purga según `AFFINAGE_RETENTION_DAYS` (después de respaldarlo).

**`ad_velocity`** — qué pasó en cada banco × pestaña × tramo entre dos fotos. Se conserva siempre.

| campo | qué es |
|---|---|
| `interval_s` | segundos entre las dos fotos |
| `consumed_usdt` | inventario que bajó **sin cambio de precio** → tomado por takers |
| `edited_usdt` | bajó pero cambió el precio → edición ambigua, no cuenta como venta |
| `restocked_usdt` | subió → reposición o cancelación |
| `exited` / `exited_usdt` | anuncios que ya no aparecen en el top |
| `entered` | anuncios nuevos en el top |
| `depth_usdt` | profundidad actual del tramo |

Cómo leerlo:
- **Velocidad** = `consumed_usdt / interval_s × 3600` (USDT/hora).
- **Tiempo de vaciado** = `depth_usdt ÷ velocidad`.
- Es un **piso**: mide órdenes abiertas y no ve lo que se vende y repone entre dos fotos; por eso existe el rastreador de 1 min.
- La velocidad solo se calcula con libros leídos completos en ambas fotos y sin huecos largos.

Ejemplo — USDT tomados por hora en el rastreador de 1 min:

```sql
SELECT method, trade_type, tier_bs,
       round(sum(consumed_usdt) / sum(interval_s) * 3600) AS usdt_per_hour
FROM ad_velocity
WHERE source = 'fast' AND observed_at > now() - interval '1 hour'
GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
```

## Planificador (`plan`)

Lee el libro en vivo y el flujo medido de takers; para cada precio indica posición, USDT delante y tiempo estimado de llenado. Cruza venta y recompra para estimar el margen neto.

```bash
docker compose exec collector python -m affinage plan --banco Banesco --capital 500 \
    --venta 100000 --recompra 5000
```

Opciones: `--yo TU_APODO`, `--comision 0.25`, `--horas 2`.

## Inicio rápido con Docker

```bash
cp .env.example .env       # define AFFINAGE_DB_PASSWORD
docker compose up -d --build
docker compose logs -f collector tracker tracker2
```

El esquema SQL se crea automáticamente al iniciar los servicios (`python -m affinage init`).

Scripts de ayuda:

| script | qué hace |
|---|---|
| `./restar-docker-compose.sh` | reconstruye y levanta todo |
| `./restar-collector.sh` | reinicia solo `collector` |
| `./restar-tracker.sh [tracker2]` | reinicia solo un rastreador |
| `./stop-docker.sh` | detiene todo |
| `./tunel_bd.sh` | túnel SSH hacia Postgres (`AFFINAGE_SSH=usuario@servidor`) |
| `./psql_local.sh -f sql/archivo.sql` | ejecuta SQL contra el túnel |
| `./traer_backups.sh` | trae y verifica respaldos por rsync |

## Ejecutar sin Docker

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export AFFINAGE_DB_PASSWORD=...
python -m affinage init
python -m affinage collect
python -m affinage track
```

## Configuración

| variable | default | descripción |
|---|---|---|
| `AFFINAGE_DB_PASSWORD` | — (obligatoria) | contraseña de Postgres |
| `AFFINAGE_DB_USER` / `AFFINAGE_DB_NAME` | `affinage` | usuario / base |
| `AFFINAGE_DB_HOST` / `AFFINAGE_DB_PORT` | `127.0.0.1` / `5434` | conexión a Postgres |
| `AFFINAGE_POLL_INTERVAL_S` | `300` | intervalo del barrido (`collect`) |
| `AFFINAGE_FAST_INTERVAL_S` | `60` | intervalo del rastreador (`track`) |
| `AFFINAGE_FAST_METHODS` | 4 bancos | payTypes del rastreador rápido |
| `AFFINAGE_FAST_TIERS` | `5000,20000,100000` | tramos del rastreador |
| `AFFINAGE_FAST2_METHODS` | 3 bancos | payTypes de `tracker2` |
| `AFFINAGE_TIERS` | `1000,5000,10000,20000,100000,200000` | tramos del barrido (VES) |
| `AFFINAGE_ROWS` | `20` | anuncios por consulta |
| `AFFINAGE_RETENTION_DAYS` | `45` | días de anuncios crudos antes de purgar |
| `AFFINAGE_ARCHIVE_DIR` | `/backups` en Docker | carpeta de respaldos `.csv.gz` |
| `AFFINAGE_ARCHIVE_MAX_DAYS` | `2` | días respaldados/purgados por pasada |

## Respaldo de `ad_snapshots`

Antes de borrar un día vencido, la purga lo exporta a `.csv.gz`, verifica filas/tamaño/sha256 y solo entonces lo borra. El respaldo se guarda en `backups/ad_snapshots_AAAA-MM-DD.csv.gz` (en Docker: `/backups`, montado desde `./backups`).

```bash
docker compose exec collector python -m affinage archive --hasta AAAA-MM-DD --dir /backups
```

## SQL de análisis

En `sql/` hay consultas agregadas de ejemplo: velocidad por tramo/puesto, efecto del precio, mercado por banco, patrones por día/hora y estado de llenado de tablas. Se pueden ejecutar con `./psql_local.sh -f sql/archivo.sql`.

## Pruebas

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

Las pruebas de archiver que usan Postgres solo corren si `AFFINAGE_TEST_DB_URL` apunta a una base desechable.

## Estructura del código

```
affinage/
  models.py         dominio: P2PAdvert, AdBook, MarketTick, AdObservation, AdVelocity
  public_market.py  cliente adv/search y mapeo a dominio
  config.py         MarketConfig desde entorno
  schema.py         tablas market_ticks, ad_snapshots, ad_velocity
  db.py             engine + creación de esquema
  repository.py     guardar sondeo + purga
  collector.py      MarketCollector: poll_once() + run()
  planner.py        planificador de posición, tiempo y margen
  archiver.py       respaldo/verificación/purga de ad_snapshots
  __main__.py       CLI: init | collect | track | plan | archive
```

## Licencia

MIT — ver [LICENSE](LICENSE).
