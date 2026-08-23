"""
exchanges.py

Gestion des exchanges via ccxt.
Interroge Binance, Coinbase et Kraken en mode sandbox pour obtenir
les taux de change en temps réel et les frais de trading.

Variables d'environnement :
  BINANCE_API_KEY / BINANCE_API_SECRET
  COINBASE_API_KEY / COINBASE_API_SECRET
  KRAKEN_API_KEY  / KRAKEN_API_SECRET
  CCXT_SANDBOX    — "true" pour activer le mode sandbox (défaut: true)
"""
import asyncio
import logging
import os
import time
from typing import Optional

import ccxt.async_support as ccxt

logger = logging.getLogger(__name__)

SANDBOX   = os.getenv("CCXT_SANDBOX", "true").lower() == "true"
MAX_RETRY = int(os.getenv("CCXT_MAX_RETRY", "3"))
RETRY_DELAY_S = float(os.getenv("CCXT_RETRY_DELAY_S", "1.0"))

# Frais de fallback si l'exchange ne les expose pas
_DEFAULT_FEES = {"binance": 0.001, "coinbase": 0.005, "kraken": 0.0016}


def _build_exchange(name: str, cls) -> ccxt.Exchange:
    """Instancie un exchange ccxt avec les credentials et le mode sandbox."""
    prefix = name.upper()
    config = {
        "apiKey":    os.getenv(f"{prefix}_API_KEY", ""),
        "secret":    os.getenv(f"{prefix}_API_SECRET", ""),
        "enableRateLimit": True,
        "timeout":   10_000,
    }
    exchange = cls(config)
    if SANDBOX and exchange.has.get("sandbox"):
        exchange.set_sandbox_mode(True)
    return exchange


class ExchangeManager:
    """
    Gère les connexions à plusieurs exchanges ccxt.
    Fournit les taux de change en temps réel et les frais de trading.
    """

    _EXCHANGES = {
        "binance":  ccxt.binance,
        "coinbase": ccxt.coinbase,
        "kraken":   ccxt.kraken,
    }

    def __init__(self):
        self._clients: dict[str, ccxt.Exchange] = {
            name: _build_exchange(name, cls)
            for name, cls in self._EXCHANGES.items()
        }
        self._fee_cache: dict[str, float] = {}

    async def close(self):
        """Ferme toutes les connexions."""
        await asyncio.gather(*[c.close() for c in self._clients.values()], return_exceptions=True)

    async def _fetch_with_retry(self, exchange: ccxt.Exchange, symbol: str) -> Optional[dict]:
        """Appelle fetch_ticker avec retry exponentiel sur erreurs réseau/rate limit."""
        for attempt in range(MAX_RETRY):
            try:
                return await exchange.fetch_ticker(symbol)
            except ccxt.RateLimitExceeded:
                wait = RETRY_DELAY_S * (2 ** attempt)
                logger.warning("%s rate limit — retry in %.1fs", exchange.id, wait)
                await asyncio.sleep(wait)
            except ccxt.BadSymbol:
                return None
            except (ccxt.NetworkError, ccxt.RequestTimeout) as e:
                wait = RETRY_DELAY_S * (2 ** attempt)
                logger.warning("%s network error (%s) — retry in %.1fs", exchange.id, e, wait)
                await asyncio.sleep(wait)
            except ccxt.ExchangeError as e:
                logger.error("%s exchange error: %s", exchange.id, e)
                return None
        logger.error("%s max retries reached for %s", exchange.id, symbol)
        return None

    async def fetch_ticker(self, symbol: str) -> dict[str, dict]:
        """
        Interroge tous les exchanges en parallèle pour un symbole donné.
        Retourne {exchange_name: {"last": float, "bid": float, "ask": float, "fee": float}}
        """
        tasks = {
            name: self._fetch_with_retry(client, symbol)
            for name, client in self._clients.items()
        }
        results = await asyncio.gather(*tasks.values(), return_exceptions=True)

        output = {}
        for name, result in zip(tasks.keys(), results):
            if isinstance(result, Exception) or result is None:
                continue
            fee = self._fee_cache.get(name) or _DEFAULT_FEES.get(name, 0.002)
            output[name] = {
                "last": result.get("last"),
                "bid":  result.get("bid"),
                "ask":  result.get("ask"),
                "fee":  fee,
                "timestamp": result.get("timestamp") or int(time.time() * 1000),
            }
        return output

    async def get_best_rate(self, base: str, quote: str) -> Optional[dict]:
        """
        Retourne l'exchange avec le meilleur taux net (après frais) pour base→quote.
        Essaie le symbole direct puis inversé.
        """
        symbol     = f"{base}/{quote}"
        symbol_inv = f"{quote}/{base}"

        tickers = await self.fetch_ticker(symbol)
        inverted = False

        if not tickers:
            tickers  = await self.fetch_ticker(symbol_inv)
            inverted = True

        if not tickers:
            return None

        best = None
        for name, data in tickers.items():
            last = data.get("last")
            if not last:
                continue
            rate     = (1 / last) if inverted else last
            net_rate = rate * (1 - data["fee"])
            if best is None or net_rate > best["net_rate"]:
                best = {
                    "exchange": name,
                    "symbol":   symbol_inv if inverted else symbol,
                    "rate":     rate,
                    "net_rate": net_rate,
                    "fee":      data["fee"],
                    "inverted": inverted,
                }
        return best

    async def get_active_exchanges(self) -> list[dict]:
        """
        Retourne la liste des exchanges actifs avec leurs frais.
        Teste la connectivité via fetch_ticker('BTC/USDT').
        """
        active = []
        results = await self.fetch_ticker("BTC/USDT")
        for name, data in results.items():
            active.append({
                "exchange": name,
                "status":   "active",
                "fee":      data["fee"],
                "btc_usdt_last": data.get("last"),
            })
        return active

    async def load_fees(self):
        """Charge les frais réels depuis les exchanges (nécessite des credentials)."""
        for name, client in self._clients.items():
            try:
                if client.has.get("fetchTradingFees"):
                    fees = await client.fetch_trading_fees()
                    # Moyenne des frais taker sur toutes les paires
                    taker_fees = [v.get("taker", 0) for v in fees.values() if isinstance(v, dict)]
                    if taker_fees:
                        self._fee_cache[name] = sum(taker_fees) / len(taker_fees)
            except Exception as e:
                logger.warning("Could not load fees for %s: %s", name, e)
