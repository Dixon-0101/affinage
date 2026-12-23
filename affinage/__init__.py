"""Affinage — P2P order book memory.

Collects and stores public Binance P2P (USDT/VES) order book data over time to provide
tactical signals (live price/spread/speed) and statistical views (seasonality).
Self-contained; designed to run 24/7 on a server without phone, bank or login.
"""

__version__ = "0.1.0"
