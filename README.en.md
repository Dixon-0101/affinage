# Affinage — P2P order book memory

[Español](README.md) · **English**

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0-D71F00?logo=sqlalchemy&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![License MIT](https://img.shields.io/badge/license-MIT-green)

24/7 collector of the **public** Binance P2P order book (USDT/VES). It stores, per **bank × tab (Buy/Sell) × amount tier**, the book price and **how fast it is moving**, for both tactical (live price/spread/speed) and statistical (day/hour seasonality) analysis.

It reads **public** data only (`c2c/adv/search`, no authentication): it never operates or touches accounts, and does not access chats or private user data. Visible ads include the public nickname Binance displays in its search; included analysis is aggregated by market, bank and tier. Requests are paced moderately to avoid abusing the endpoint.

> **Full case study on my portfolio:** [me.deprecadoporia.com/proyectos/affinage](https://me.deprecadoporia.com/proyectos/affinage)

## Why it matters

- On Binance P2P the price changes by **bank, tab and amount tier**; looking only at the best ad does not tell you how much inventory is ahead or how fast the market is moving.
- Affinage measures taker flow per bank and tier so you can estimate how long your ad would take to fill and compare the net margin between selling and buying back.
- The planner combines the live book with that measured flow to show price, USDT ahead, estimated time and net cycles after fees.

## Demo

![Affinage demo: planner over the live order book](docs/assets/demo.gif)

Sample real output from the planner (local run with a live book and a test tracker, 2026-12-25):

```text
VENDER (tu anuncio en Comprar) · tramo 100,000 Bs · takers ≈ 6,579 USDT/h (fast, tramo 100,000, últimas 2 h)
  pos        precio   vs mejor   USDT delante  tiempo
    1       1129.99     -0.00%              0  ≈ 5 min
    3       1132.44     +0.22%            263  ≈ 7 min
   21       1135.10     +0.45%          9,001  ≈ 1.4 h

RECOMPRAR (tu anuncio en Vender) · tramo 5,000 Bs · takers ≈ 1,772 USDT/h (fast, tramo 5,000, últimas 2 h)
  pos        precio   vs mejor   USDT delante  tiempo
    1       1123.79     -0.00%              0  ≈ 17 min
   21       1110.00     +1.23%          9,907  > 4 h (irreal)

CICLOS · neto tras 0.25% de comisión por lado · USDT sobre 500.0 · tiempo venta + recompra
  venta \ recompra                  pos 1                pos 21
  pos 1                    +0.05% +0.3 21m      +1.30% +6.5 >4h!
  pos 3                    +0.27% +1.3 24m      +1.52% +7.6 >4h!
  pos 21                  +0.51% +2.5 1.7h      +1.76% +8.8 >4h!

Tiempo = (USDT delante + tu capital) ÷ flujo de takers: aproximado. No ve anuncios nuevos que se te pongan delante ni takers que eligen por reputación.
```

## Architecture

```mermaid
flowchart LR
    SRC["Binance P2P · public API c2c/adv/search"] --> COL["collector (5 min)<br/>7 banks × 2 tabs × 6 tiers"]
    SRC --> TRK["tracker / tracker2 (1 min)<br/>Banesco, BDV, BNC, Bancamiga + Mercantil, Provincial, Pago Móvil"]
    SRC --> PLN["plan<br/>live book + measured flow"]
    COL --> DB[("PostgreSQL<br/>market_ticks · ad_snapshots · ad_velocity")]
    TRK --> DB
    DB --> PLN
    DB --> ARC["archiver<br/>.csv.gz + sha256 verification"]
```

## Components

| service | command | interval | banks | stores |
|---|---|---|---|---|
| `collector` | `collect` | 5 min | all 7 configured | ticks + ads + velocity (`source=sweep`) |
| `tracker` | `track` | 1 min | Banesco, BDV, BNC, Bancamiga (5k/20k/100k tiers) | ads + fine velocity (`source=fast`) |
| `tracker2` | `track` | 1 min | Mercantil, Provincial, Pago Móvil (5k/20k/100k tiers) | same (`source=fast`) |

Each tier is queried with the book **already filtered by that amount** (`transAmount`), like the website when you type an amount.

## Data model

**`market_ticks`** — book summary per poll × bank × tab × tier (from sweep only). Kept forever.

| field | meaning |
|---|---|
| `best_price` | best price accepted by the tier |
| `vwap` | volume-weighted average price to fill the tier |
| `depth_usdt` | USDT available in ads accepting the tier |
| `n_ads` | number of ads accepting the tier |

**`ad_snapshots`** — each ad seen in each poll (`adv_no`, price, inventory, limits, `tiers_seen`). Raw and heavy; purged per `AFFINAGE_RETENTION_DAYS` (after archiving).

**`ad_velocity`** — what happened per bank × tab × tier between two snapshots. Kept forever.

| field | meaning |
|---|---|
| `interval_s` | seconds between snapshots |
| `consumed_usdt` | inventory dropped **without a price change** → taken by takers |
| `edited_usdt` | dropped but price changed → ambiguous edit, not counted as a sale |
| `restocked_usdt` | increased → restock or cancellation |
| `exited` / `exited_usdt` | ads no longer in the top |
| `entered` | new ads in the top |
| `depth_usdt` | current tier depth |

How to read it:
- **Speed** = `consumed_usdt / interval_s × 3600` (USDT/hour).
- **Drain time** = `depth_usdt ÷ speed`.
- It is a **floor**: measures open orders and misses volume sold and restocked between snapshots; that is why the 1-minute tracker exists.
- Speed is only computed when both snapshots are complete and there is no long gap.

Example — USDT taken per hour in the 1-minute tracker:

```sql
SELECT method, trade_type, tier_bs,
       round(sum(consumed_usdt) / sum(interval_s) * 3600) AS usdt_per_hour
FROM ad_velocity
WHERE source = 'fast' AND observed_at > now() - interval '1 hour'
GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
```

## Planner (`plan`)

Reads the live book and measured taker flow; for each price it reports your position, USDT in front of you and estimated fill time. It cross-checks sell and buy legs to estimate net margin.

```bash
docker compose exec collector python -m affinage plan --banco Banesco --capital 500 \
    --venta 100000 --recompra 5000
```

Options: `--yo YOUR_NICK`, `--comision 0.25`, `--horas 2`.

## Quick start with Docker

```bash
cp .env.example .env       # set AFFINAGE_DB_PASSWORD
docker compose up -d --build
docker compose logs -f collector tracker tracker2
```

The SQL schema is created automatically when services start (`python -m affinage init`).

Helper scripts:

| script | purpose |
|---|---|
| `./restar-docker-compose.sh` | rebuild and start everything |
| `./restar-collector.sh` | restart only `collector` |
| `./restar-tracker.sh [tracker2]` | restart only one tracker |
| `./stop-docker.sh` | stop everything |
| `./tunel_bd.sh` | SSH tunnel to Postgres (`AFFINAGE_SSH=user@server`) |
| `./psql_local.sh -f sql/file.sql` | run SQL through the tunnel |
| `./traer_backups.sh` | fetch and verify backups over rsync |

## Running without Docker

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export AFFINAGE_DB_PASSWORD=...
python -m affinage init
python -m affinage collect
python -m affinage track
```

## Configuration

| variable | default | description |
|---|---|---|
| `AFFINAGE_DB_PASSWORD` | — (required) | Postgres password |
| `AFFINAGE_DB_USER` / `AFFINAGE_DB_NAME` | `affinage` | user / database |
| `AFFINAGE_DB_HOST` / `AFFINAGE_DB_PORT` | `127.0.0.1` / `5434` | Postgres connection |
| `AFFINAGE_POLL_INTERVAL_S` | `300` | sweep interval (`collect`) |
| `AFFINAGE_FAST_INTERVAL_S` | `60` | tracker interval (`track`) |
| `AFFINAGE_FAST_METHODS` | 4 banks | fast tracker payTypes |
| `AFFINAGE_FAST_TIERS` | `5000,20000,100000` | tracker tiers |
| `AFFINAGE_FAST2_METHODS` | 3 banks | `tracker2` payTypes |
| `AFFINAGE_TIERS` | `1000,5000,10000,20000,100000,200000` | sweep tiers (VES) |
| `AFFINAGE_ROWS` | `20` | ads per query |
| `AFFINAGE_RETENTION_DAYS` | `45` | days of raw ads before purge |
| `AFFINAGE_ARCHIVE_DIR` | `/backups` in Docker | `.csv.gz` archive folder |
| `AFFINAGE_ARCHIVE_MAX_DAYS` | `2` | days archived/purged per pass |

## Archiving `ad_snapshots`

Before deleting an expired day, the purge exports it to `.csv.gz`, verifies row count/size/sha256 and only then deletes it. Files are stored in `backups/ad_snapshots_YYYY-MM-DD.csv.gz` (in Docker: `/backups`, mounted from `./backups`).

```bash
docker compose exec collector python -m affinage archive --hasta YYYY-MM-DD --dir /backups
```

## Analysis SQL

`sql/` contains example aggregate queries: speed by tier/position, price effect, market by bank, day/hour patterns and table-fill status. Run them with `./psql_local.sh -f sql/file.sql`.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

Archiver database tests only run when `AFFINAGE_TEST_DB_URL` points to a disposable database.

## Code layout

```
affinage/
  models.py         domain: P2PAdvert, AdBook, MarketTick, AdObservation, AdVelocity
  public_market.py  adv/search client and domain mapping
  config.py         MarketConfig from environment
  schema.py         market_ticks, ad_snapshots, ad_velocity tables
  db.py             engine + schema creation
  repository.py     save a poll + purge
  collector.py      MarketCollector: poll_once() + run()
  planner.py        position, time and margin planner
  archiver.py       archive/verify/purge ad_snapshots
  __main__.py       CLI: init | collect | track | plan | archive
```

## License

MIT — see [LICENSE](LICENSE).
