"""
routing.py

Calcule le chemin de conversion optimal en tenant compte de :
  1. Taux de change en temps réel (ExchangeManager via ccxt)
  2. Frais de ramp fiat→crypto (TransakManager)
  3. Frais de gas estimés (constants par réseau)

Fallback sur les données simulées si ccxt est indisponible.
"""
import logging
from typing import Optional

from fastapi import HTTPException

from data.exchanges_simulated import EXCHANGES
from exchanges import ExchangeManager
from transak import TransakManager, DEFAULT_TRANSAK_FEE_PCT

logger = logging.getLogger(__name__)

# Frais de gas estimés en USD par réseau
GAS_FEES_USD: dict[str, float] = {
    "ethereum":    5.0,
    "base":        0.05,
    "base-sepolia": 0.01,
    "polygon":     0.02,
    "arbitrum":    0.10,
}

# Devises fiat reconnues (pour détecter si currency_from est fiat)
FIAT_CURRENCIES = {"USD", "EUR", "GBP", "CHF", "JPY", "CAD", "AUD", "SGD", "HKD", "BRL"}


# ── Graphe de taux ────────────────────────────────────────────────────────────

def _build_graph_from_simulated() -> dict:
    graph: dict = {}
    for ex in EXCHANGES.values():
        for symbol, rate in ex["pairs"].items():
            base, quote = symbol.split("/")
            graph.setdefault(base, {})[quote] = rate
            graph.setdefault(quote, {})[base] = 1 / rate
    return graph


async def _build_graph_live(exchange_mgr: ExchangeManager) -> dict:
    """Construit le graphe depuis les tickers ccxt en temps réel."""
    graph: dict = {}
    pairs = set()
    for ex in EXCHANGES.values():
        pairs.update(ex["pairs"].keys())

    for symbol in pairs:
        base, quote = symbol.split("/")
        result = await exchange_mgr.fetch_ticker(symbol)
        if not result:
            continue
        # Prend le meilleur taux parmi les exchanges disponibles
        best_rate = max(
            (d["last"] for d in result.values() if d.get("last")),
            default=None,
        )
        if best_rate:
            graph.setdefault(base, {})[quote] = best_rate
            graph.setdefault(quote, {})[base] = 1 / best_rate

    return graph if graph else _build_graph_from_simulated()


# ── BFS ───────────────────────────────────────────────────────────────────────

def _bfs(graph: dict, start: str, end: str) -> list[str]:
    if start == end:
        return [start]
    visited, queue = {start}, [(start, [start])]
    while queue:
        current, path = queue.pop(0)
        for neighbor in graph.get(current, {}):
            if neighbor == end:
                return path + [neighbor]
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append((neighbor, path + [neighbor]))
    return []


def _convert(graph: dict, path: list[str], amount: float) -> float:
    for i in range(len(path) - 1):
        amount *= graph[path[i]][path[i + 1]]
    return round(amount, 6)


# ── Calcul des frais ──────────────────────────────────────────────────────────

async def _get_exchange_fees(
    exchange_mgr: ExchangeManager,
    path: list[str],
) -> list[dict]:
    """Retourne le meilleur exchange et ses frais pour chaque étape du chemin."""
    steps = []
    for i in range(len(path) - 1):
        best = await exchange_mgr.get_best_rate(path[i], path[i + 1])
        if best:
            steps.append(best)
        else:
            # Fallback sur données simulées
            from liquidity_router import best_exchange as sim_best
            sim = sim_best(path[i], path[i + 1])
            if sim:
                steps.append(sim)
    return steps


async def _get_transak_fees(
    transak_mgr: TransakManager,
    currency_from: str,
    currency_to: str,
    amount: float,
    network: str,
) -> Optional[dict]:
    """Retourne les frais Transak si currency_from est une devise fiat."""
    if currency_from not in FIAT_CURRENCIES:
        return None
    try:
        return await transak_mgr.get_price_quote(
            fiat=currency_from,
            crypto=currency_to,
            amount=amount,
            network=network,
        )
    except Exception as e:
        logger.warning("Transak price quote failed: %s — using default fee", e)
        return {
            "fiat": currency_from,
            "crypto": currency_to,
            "fiat_amount": amount,
            "transak_fee_pct": DEFAULT_TRANSAK_FEE_PCT,
            "transak_fee": round(amount * DEFAULT_TRANSAK_FEE_PCT, 4),
            "network_fee": 0,
            "source": "fallback",
        }


def _total_fees(
    exchange_steps: list[dict],
    transak_quote: Optional[dict],
    amount: float,
    network: str,
) -> dict:
    """Agrège tous les frais en un résumé."""
    exchange_fee_pct = sum(s.get("fee", 0) for s in exchange_steps)
    exchange_fee_usd = round(amount * exchange_fee_pct, 4)

    transak_fee_usd = 0.0
    transak_fee_pct = 0.0
    if transak_quote:
        transak_fee_usd = float(transak_quote.get("transak_fee", 0) or 0)
        transak_fee_pct = float(transak_quote.get("transak_fee_pct", 0) or 0)

    gas_usd = GAS_FEES_USD.get(network, 1.0)

    return {
        "exchange_fee_pct":  round(exchange_fee_pct, 6),
        "exchange_fee_usd":  exchange_fee_usd,
        "transak_fee_pct":   round(transak_fee_pct, 6),
        "transak_fee_usd":   transak_fee_usd,
        "gas_fee_usd":       gas_usd,
        "total_fee_usd":     round(exchange_fee_usd + transak_fee_usd + gas_usd, 4),
    }


# ── Point d'entrée principal ──────────────────────────────────────────────────

async def find_best_route(
    currency_from: str,
    currency_to: str,
    amount: float,
    network: str = "base-sepolia",
    use_live_rates: bool = True,
) -> dict:
    exchange_mgr = ExchangeManager()
    transak_mgr  = TransakManager()

    try:
        # Construction du graphe
        if use_live_rates:
            try:
                graph = await _build_graph_live(exchange_mgr)
            except Exception as e:
                logger.warning("Live rates failed (%s) — falling back to simulated", e)
                graph = _build_graph_from_simulated()
        else:
            graph = _build_graph_from_simulated()

        if currency_from not in graph:
            raise HTTPException(status_code=404, detail=f"Currency not found: {currency_from}")
        if currency_to not in graph:
            raise HTTPException(status_code=404, detail=f"Currency not found: {currency_to}")

        path = _bfs(graph, currency_from, currency_to)
        if not path:
            raise HTTPException(status_code=404, detail=f"No route from {currency_from} to {currency_to}")

        converted       = _convert(graph, path, amount)
        exchange_steps  = await _get_exchange_fees(exchange_mgr, path)
        transak_quote   = await _get_transak_fees(transak_mgr, currency_from, currency_to, amount, network)
        fees            = _total_fees(exchange_steps, transak_quote, amount, network)

        return {
            "amount":           amount,
            "currency_from":    currency_from,
            "currency_to":      currency_to,
            "network":          network,
            "path":             path,
            "converted_amount": converted,
            "exchanges":        exchange_steps,
            "transak":          transak_quote,
            "fees":             fees,
        }
    finally:
        await exchange_mgr.close()
