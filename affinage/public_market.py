"""Lectura del order book P2P PÚBLICO de Binance (ToS-safe) + mapeo a dominio.

El endpoint ``c2c/adv/search`` NO autentica, NO opera y NO toca ninguna cuenta: son los
mismos datos que ve cualquiera en la web sin iniciar sesión. Autocontenido.
"""

from __future__ import annotations

import asyncio
import logging
from decimal import Decimal
from typing import Any

import requests

from affinage.models import AdBook, OrderSide, P2PAdvert

logger = logging.getLogger(__name__)

SEARCH_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
_HEADERS = {
    "content-type": "application/json",
    "accept": "*/*",
    "user-agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
}
DEFAULT_ROWS = 20

# Insignias de comerciante que trae ``userIdentity`` en el endpoint público.
_MERCHANT_LABELS = {
    "BLOCK_MERCHANT": "Comerciante Block",
    "MASS_MERCHANT": "Comerciante",
    "MERCHANT": "Comerciante",
}


def advertiser_badge(advertiser: dict[str, Any]) -> tuple[bool, str | None]:
    """(¿es comerciante?, insignia legible) a partir del sub-objeto ``advertiser``."""
    is_merchant = (advertiser.get("userType") or "").lower() == "merchant"
    identity = advertiser.get("userIdentity") or ""
    label = _MERCHANT_LABELS.get(identity)
    if not label and is_merchant:
        label = "Comerciante"
    vip = advertiser.get("vipLevel")
    if vip:
        label = f"{label} · VIP {vip}" if label else f"VIP {vip}"
    return is_merchant, label


def advert_from_search_item(entry: dict[str, Any], trade_type: OrderSide) -> P2PAdvert:
    """Un elemento de ``c2c/adv/search`` → ``P2PAdvert``. Precios como ``Decimal(str(...))``
    para no perder los 3 decimales que a veces trae ``price``."""
    adv = entry.get("adv") or {}
    advertiser = entry.get("advertiser") or {}
    methods = tuple(
        m["identifier"] for m in adv.get("tradeMethods") or [] if m.get("identifier")
    )
    finish_rate = advertiser.get("monthFinishRate")
    is_merchant, badge = advertiser_badge(advertiser)
    return P2PAdvert(
        adv_no=str(adv.get("advNo")),
        trade_type=trade_type,
        price=Decimal(str(adv["price"])),
        available=Decimal(str(adv.get("surplusAmount") or 0)),
        min_amount=Decimal(str(adv.get("minSingleTransAmount") or 0)),
        max_amount=Decimal(str(adv.get("maxSingleTransAmount") or 0)),
        methods=methods,
        merchant=str(advertiser.get("nickName") or "?"),
        finish_rate=Decimal(str(finish_rate)) if finish_rate is not None else None,
        month_orders=advertiser.get("monthOrderCount"),
        is_merchant=is_merchant,
        badge=badge,
    )


class PublicMarketClient:
    """Consulta anuncios públicos de un par (por defecto USDT/VES). Solo lectura."""

    def __init__(self, asset: str = "USDT", fiat: str = "VES",
                 proxies: dict | None = None) -> None:
        self._asset = asset
        self._fiat = fiat
        self._proxies = proxies

    def _session(self) -> requests.Session:
        s = requests.Session()
        s.trust_env = False  # ignora HTTP(S)_PROXY del entorno
        return s

    def _search_sync(self, trade_type: str, method: str | None, rows: int,
                     trans_amount: str | None) -> list[dict]:
        body = {
            "asset": self._asset, "fiat": self._fiat, "tradeType": trade_type,
            "page": 1, "rows": rows,
            "payTypes": [method] if method else [],
            "publisherType": None,
            "transAmount": trans_amount or "",
        }
        resp = self._session().post(SEARCH_URL, json=body, headers=_HEADERS,
                                    proxies=self._proxies, timeout=20)
        if resp.status_code != 200:
            raise RuntimeError(f"adv/search HTTP {resp.status_code}: {resp.text[:200]}")
        payload = resp.json()
        if not payload.get("success", True):
            raise RuntimeError(f"adv/search respondió error: {payload.get('message')}")
        return payload.get("data") or []

    async def fetch_book(self, trade_type: OrderSide, method: str | None,
                         rows: int = DEFAULT_ROWS,
                         trans_amount: str | None = None) -> AdBook:
        """Libro de una pestaña (``BUY``/``SELL``) para ``method`` (o todos si ``None``).
        Un anuncio que no se pueda mapear se registra y se salta."""
        raw = await asyncio.to_thread(
            self._search_sync, trade_type.value, method, rows, trans_amount
        )
        ads: list[P2PAdvert] = []
        for item in raw:
            try:
                ads.append(advert_from_search_item(item, trade_type))
            except Exception as exc:  # noqa: BLE001
                logger.warning("No se pudo mapear un anuncio (%s): %s", trade_type, exc)
        return AdBook(trade_type, method or "", tuple(ads))
