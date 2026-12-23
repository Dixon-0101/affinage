"""Respaldo comprimido antes de purgar: un .csv.gz por día de Venezuela, verificado contra la base,
y solo se borra lo respaldado.

Las pruebas sin base siempre corren. Las de integración exigen ``AFFINAGE_TEST_DB_URL`` apuntando a una
base DESECHABLE (se vacía ``ad_snapshots``), p. ej.:
    docker run -d --rm --name pgtest -e POSTGRES_PASSWORD=x -p 127.0.0.1:55432:5432 postgres:17
    AFFINAGE_TEST_DB_URL=postgresql+psycopg://postgres:x@127.0.0.1:55432/postgres python -m pytest -q
"""

import csv
import gzip
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from affinage.archiver import COLUMNS, VET, ArchiveError, SnapshotArchiver
from affinage.db import create_schema

DB_URL = os.environ.get("AFFINAGE_TEST_DB_URL")
needs_db = pytest.mark.skipif(not DB_URL, reason="define AFFINAGE_TEST_DB_URL (base desechable)")


# ---------------------------------------------------------------- sin base
def test_el_dia_va_de_medianoche_a_medianoche_de_venezuela():
    start, end = SnapshotArchiver.day_bounds(date(2026, 11, 2))
    assert start == datetime(2026, 11, 2, 4, tzinfo=timezone.utc)   # 00:00 VET = 04:00 UTC
    assert end - start == timedelta(days=1)


def test_nombre_del_archivo(tmp_path):
    archiver = SnapshotArchiver(None, tmp_path)
    assert archiver.file_for(date(2026, 11, 2)) == tmp_path / "ad_snapshots_2026-11-02.csv.gz"


def _write_gz(path: Path, header, rows):
    with gzip.open(path, "wt", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def test_scan_cuenta_filas_y_calcula_el_sha(tmp_path):
    path = tmp_path / "x.csv.gz"
    _write_gz(path, COLUMNS, [["a"] * len(COLUMNS), ["b,\"c\"\nd"] + ["z"] * (len(COLUMNS) - 1)])
    rows, digest = SnapshotArchiver.scan(path)
    assert rows == 2                       # un campo con coma, comillas y salto de línea cuenta como 1 fila
    assert len(digest) == 64


def test_scan_rechaza_un_encabezado_distinto(tmp_path):
    path = tmp_path / "x.csv.gz"
    _write_gz(path, ("otra", "cosa"), [["1", "2"]])
    with pytest.raises(ArchiveError):
        SnapshotArchiver.scan(path)


def test_sin_manifiesto_no_hay_datos(tmp_path):
    assert SnapshotArchiver.load_manifest(tmp_path / "ad_snapshots_2026-11-02.csv.gz") is None


# ---------------------------------------------------------------- con base
@pytest.fixture
async def engine():
    eng = create_async_engine(DB_URL)
    await create_schema(eng)
    async with eng.begin() as conn:
        await conn.execute(text("TRUNCATE ad_snapshots RESTART IDENTITY"))
    yield eng
    await eng.dispose()


async def _insert(engine, day: date, n: int, hour: int = 12, merchant: str = "m"):
    at = datetime(day.year, day.month, day.day, hour, tzinfo=VET)
    async with engine.begin() as conn:
        for i in range(n):
            await conn.execute(text(
                "INSERT INTO ad_snapshots (observed_at, source, method, trade_type, adv_no, price, "
                "surplus_usdt, min_bs, max_bs, merchant, n_methods, tiers_seen) VALUES "
                "(:at, 'fast', 'BNC', 'BUY', :adv, 1000.5, 123.45, 1000, 900000, :m, 1, '5000|20000')"),
                {"at": at + timedelta(minutes=i), "adv": f"A{i}", "m": merchant})


async def _count(engine) -> int:
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT COUNT(*) FROM ad_snapshots"))).scalar_one()


D1, D2, D3 = date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)


@needs_db
async def test_purga_respalda_y_borra_solo_los_dias_completos(engine, tmp_path):
    await _insert(engine, D1, 3)
    await _insert(engine, D2, 2)
    await _insert(engine, D3, 4)
    archiver = SnapshotArchiver(engine, tmp_path)
    before = datetime(2026, 11, 4, 0, tzinfo=VET)            # el día 3 NO está completo antes del corte
    assert await archiver.purge_before(before) == 5
    assert await _count(engine) == 4                         # quedan las filas del día 3
    for day, expected in ((D1, 3), (D2, 2)):
        path = archiver.file_for(day)
        rows, digest = SnapshotArchiver.scan(path)
        assert rows == expected
        manifest = SnapshotArchiver.load_manifest(path)
        assert manifest["rows"] == expected and manifest["sha256"] == digest
        assert (tmp_path / f"{path.name}.sha256").read_text().split()[0] == digest
    assert not archiver.file_for(D3).exists()
    assert not list(tmp_path.glob("*.partial"))


@needs_db
async def test_contenido_respaldado_se_puede_restaurar(engine, tmp_path):
    await _insert(engine, D1, 3, merchant='raro,"nombre"\nlinea2')
    archiver = SnapshotArchiver(engine, tmp_path)
    await archiver.archive_before(datetime(2026, 11, 3, tzinfo=VET), delete=False)
    with gzip.open(archiver.file_for(D1), "rt", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [r["merchant"] for r in rows] == ['raro,"nombre"\nlinea2'] * 3
    assert rows[0]["price"] == "1000.50000000" and rows[0]["tiers_seen"] == "5000|20000"
    assert await _count(engine) == 3                          # sin --purgar no se borra nada


@needs_db
async def test_es_idempotente(engine, tmp_path):
    await _insert(engine, D1, 3)
    archiver = SnapshotArchiver(engine, tmp_path)
    before = datetime(2026, 11, 3, tzinfo=VET)
    assert await archiver.purge_before(before) == 3
    mtime = archiver.file_for(D1).stat().st_mtime_ns
    assert await archiver.purge_before(before) == 0
    assert archiver.file_for(D1).stat().st_mtime_ns == mtime


@needs_db
async def test_si_la_verificacion_falla_no_borra_nada(engine, tmp_path, monkeypatch):
    await _insert(engine, D1, 3)
    archiver = SnapshotArchiver(engine, tmp_path)
    monkeypatch.setattr(SnapshotArchiver, "scan", staticmethod(lambda path: (999, "x" * 64)))
    with pytest.raises(ArchiveError):
        await archiver.purge_before(datetime(2026, 11, 3, tzinfo=VET))
    assert await _count(engine) == 3
    assert not list(tmp_path.iterdir())                       # ni definitivo ni .partial


@needs_db
async def test_una_fila_tardia_nunca_se_borra_sin_respaldo(engine, tmp_path):
    await _insert(engine, D1, 3)
    archiver = SnapshotArchiver(engine, tmp_path)
    before = datetime(2026, 11, 3, tzinfo=VET)
    await archiver.archive_before(before, delete=False)       # respalda el día 1
    await _insert(engine, D1, 1, hour=20)                     # llega una fila tardía (id mayor)
    assert await archiver.purge_before(before) == 3           # borra solo lo respaldado
    assert await _count(engine) == 1                          # la tardía sigue en la base


@needs_db
async def test_la_purga_procesa_pocos_dias_por_vez(engine, tmp_path):
    await _insert(engine, D1, 2)
    await _insert(engine, D2, 2)
    archiver = SnapshotArchiver(engine, tmp_path, max_days_per_run=1)
    before = datetime(2026, 11, 4, tzinfo=VET)
    assert await archiver.purge_before(before) == 2           # solo el día 1
    assert await _count(engine) == 2
    assert await archiver.purge_before(before) == 2           # la siguiente pasada toma el día 2
    assert await _count(engine) == 0
