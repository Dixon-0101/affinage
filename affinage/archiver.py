"""Respaldo comprimido de los anuncios crudos (``ad_snapshots``) ANTES de purgarlos.

Por qué: ``ad_snapshots`` pesa ~350 MB/día y se purga a los N días; lo purgado no vuelve, y esa foto
minuto a minuto sirve para recalcular velocidades o estudiar a un comerciante. Antes de borrar un
día se exporta a un ``.csv.gz`` (un archivo por día de Venezuela), se VERIFICA (se relee el archivo
y se compara el número de filas con el de la base) y solo entonces se borra ese día. Si algo falla,
no se borra nada de lo que no esté respaldado. El borrado solo toca filas con ``id <= max_id``
exportado, así una fila que llegara tarde nunca se pierde sin respaldo.

Cada respaldo trae, junto al ``.csv.gz``, un ``.json`` (filas, tamaño, sha256, max_id) y un
``.sha256`` (para ``sha256sum -c``). Un archivo ya verificado nunca se sobrescribe.
"""

from __future__ import annotations

import asyncio
import csv
import gzip
import hashlib
import json
import logging
import os
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from psycopg import sql
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from affinage.models import ArchivedDay

logger = logging.getLogger(__name__)

VET = timezone(timedelta(hours=-4))   # Venezuela, sin horario de verano
TABLE = "ad_snapshots"
# Sin ``id`` (en una restauración la base destino asigna el suyo).
COLUMNS = ("observed_at", "source", "method", "trade_type", "adv_no", "price",
           "surplus_usdt", "min_bs", "max_bs", "merchant", "n_methods", "tiers_seen")
GZIP_LEVEL = 6
MAX_DAYS_PER_RUN = 2   # una purga procesa pocos días a la vez para no frenar el sondeo


class ArchiveError(RuntimeError):
    """El respaldo no se pudo crear o verificar: no se borró nada."""


class SnapshotArchiver:
    def __init__(self, engine: AsyncEngine, directory: Path,
                 max_days_per_run: int = MAX_DAYS_PER_RUN) -> None:
        self._engine = engine
        self._dir = Path(directory)
        self._max_days = max_days_per_run

    # ---- utilidades puras -------------------------------------------------------------
    @staticmethod
    def day_bounds(day: date) -> tuple[datetime, datetime]:
        """[00:00, 24:00) hora de Venezuela de ``day``, con zona horaria."""
        start = datetime.combine(day, time.min, tzinfo=VET)
        return start, start + timedelta(days=1)

    def file_for(self, day: date) -> Path:
        return self._dir / f"{TABLE}_{day.isoformat()}.csv.gz"

    @staticmethod
    def scan(path: Path) -> tuple[int, str]:
        """Relee un ``.csv.gz``: (filas de datos, sha256 del archivo). Valida el encabezado."""
        digest = hashlib.sha256()
        with open(path, "rb") as raw:
            for block in iter(lambda: raw.read(1 << 20), b""):
                digest.update(block)
        with gzip.open(path, "rt", newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            header = next(reader, None)
            if tuple(header or ()) != COLUMNS:
                raise ArchiveError(f"{path.name}: encabezado inesperado {header!r}")
            rows = sum(1 for _ in reader)
        return rows, digest.hexdigest()

    @staticmethod
    def load_manifest(path: Path) -> dict | None:
        meta = path.with_name(path.name.removesuffix(".csv.gz") + ".json")
        if not meta.exists():
            return None
        return json.loads(meta.read_text(encoding="utf-8"))

    # ---- API ---------------------------------------------------------------------------
    async def purge_before(self, before: datetime) -> int:
        """Respalda y borra los días COMPLETOS anteriores a ``before`` (a lo sumo
        ``max_days_per_run`` por llamada). Devuelve cuántas filas borró."""
        done = await self.archive_before(before, delete=True, limit=self._max_days)
        return sum(d.deleted for d in done)

    async def archive_before(self, before: datetime, *, delete: bool,
                             limit: int | None = None) -> list[ArchivedDay]:
        """Respalda (y si ``delete``, borra) los días completos cuyo fin sea <= ``before``."""
        done: list[ArchivedDay] = []
        for day in await self._days_before(before):
            if limit is not None and len(done) >= limit:
                break
            archived = await self._archive_day(day)
            if archived is None:
                continue
            if delete:
                archived = replace(archived, deleted=await self._delete_day(day, archived))
            logger.info("respaldo %s: %s filas → %s (%.1f MB)%s", day, archived.rows,
                        archived.path.name, archived.size_bytes / 1e6,
                        f", borradas {archived.deleted}" if delete else "")
            done.append(archived)
        return done

    # ---- internos ----------------------------------------------------------------------
    async def _days_before(self, before: datetime) -> list[date]:
        async with self._engine.connect() as conn:
            first = (await conn.execute(text(f"SELECT MIN(observed_at) FROM {TABLE}"))).scalar_one()
        if first is None:
            return []
        day, days = first.astimezone(VET).date(), []
        while self.day_bounds(day)[1] <= before:
            days.append(day)
            day += timedelta(days=1)
        return days

    async def _stats(self, start: datetime, end: datetime, up_to_id: int | None = None) -> tuple[int, int]:
        """(filas, mayor id) del día; con ``up_to_id`` solo cuenta filas ya respaldadas."""
        extra = " AND id <= :up_to" if up_to_id is not None else ""
        params = {"s": start, "e": end} | ({"up_to": up_to_id} if up_to_id is not None else {})
        async with self._engine.connect() as conn:
            row = (await conn.execute(text(
                f"SELECT COUNT(*), COALESCE(MAX(id), 0) FROM {TABLE} "
                f"WHERE observed_at >= :s AND observed_at < :e{extra}"), params)).one()
        return int(row[0]), int(row[1])

    async def _archive_day(self, day: date) -> ArchivedDay | None:
        start, end = self.day_bounds(day)
        rows_in_db, _ = await self._stats(start, end)
        if rows_in_db == 0:
            return None                      # nada que respaldar (ya purgado o sin datos)
        final = self.file_for(day)
        if final.exists():
            return await self._reuse(day, start, end, final)
        return await self._export(day, start, end, final)

    async def _reuse(self, day: date, start: datetime, end: datetime, final: Path) -> ArchivedDay | None:
        """Hay un respaldo previo (p. ej. una corrida que respaldó y no alcanzó a borrar)."""
        manifest = self.load_manifest(final)
        if manifest is None:
            raise ArchiveError(f"{final.name} existe sin su .json: revisar a mano (no se sobrescribe)")
        rows, digest = await asyncio.to_thread(self.scan, final)
        if rows != manifest["rows"] or digest != manifest["sha256"]:
            raise ArchiveError(f"{final.name} no coincide con su .json: revisar a mano")
        covered, _ = await self._stats(start, end, up_to_id=manifest["max_id"])
        if covered != manifest["rows"]:
            logger.error("respaldo %s: quedan filas en la base que el respaldo no cubre "
                         "(%s cubiertas de %s); no se borra, revisar a mano", day, covered, manifest["rows"])
            return None
        return ArchivedDay(day, rows, final, final.stat().st_size, digest, manifest["max_id"])

    async def _export(self, day: date, start: datetime, end: datetime, final: Path) -> ArchivedDay | None:
        self._dir.mkdir(parents=True, exist_ok=True)
        partial = final.with_name(final.name + ".partial")
        query = sql.SQL("COPY (SELECT {cols} FROM {table} WHERE observed_at >= %s AND observed_at < %s "
                        "ORDER BY observed_at, id) TO STDOUT WITH (FORMAT csv, HEADER true)").format(
            cols=sql.SQL(", ").join(sql.Identifier(c) for c in COLUMNS), table=sql.Identifier(TABLE))
        try:
            async with self._engine.connect() as conn:
                # Una sola foto de la base para contar y exportar: el conteo y el archivo coinciden.
                await conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
                expected, max_id = (await conn.execute(text(
                    f"SELECT COUNT(*), COALESCE(MAX(id), 0) FROM {TABLE} "
                    "WHERE observed_at >= :s AND observed_at < :e"), {"s": start, "e": end})).one()
                driver = (await conn.get_raw_connection()).driver_connection
                with open(partial, "wb") as raw:
                    with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=GZIP_LEVEL, mtime=0) as gz:
                        async with driver.cursor() as cur:
                            async with cur.copy(query, (start, end)) as copy:
                                async for block in copy:
                                    gz.write(bytes(block))
                    raw.flush()
                    os.fsync(raw.fileno())
            rows, digest = await asyncio.to_thread(self.scan, partial)
            if rows != expected:
                raise ArchiveError(f"{day}: el archivo tiene {rows} filas y la base {expected}")
        except Exception:
            partial.unlink(missing_ok=True)
            raise
        os.replace(partial, final)
        manifest = {"tabla": TABLE, "dia_vet": day.isoformat(), "rows": rows,
                    "columnas": list(COLUMNS), "bytes": final.stat().st_size, "sha256": digest,
                    "max_id": int(max_id), "creado": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        final.with_name(final.name.removesuffix(".csv.gz") + ".json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        final.with_name(final.name + ".sha256").write_text(f"{digest}  {final.name}\n", encoding="utf-8")
        return ArchivedDay(day, rows, final, final.stat().st_size, digest, int(max_id))

    async def _delete_day(self, day: date, archived: ArchivedDay) -> int:
        start, end = self.day_bounds(day)
        async with self._engine.begin() as conn:
            result = await conn.execute(text(
                f"DELETE FROM {TABLE} WHERE observed_at >= :s AND observed_at < :e AND id <= :up_to"),
                {"s": start, "e": end, "up_to": archived.max_id})
        deleted = result.rowcount or 0
        if deleted != archived.rows:
            logger.warning("respaldo %s: se respaldaron %s filas y se borraron %s", day, archived.rows, deleted)
        return deleted
