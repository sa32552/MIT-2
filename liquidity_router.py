from typing import Optional
from data.exchanges_simulated import EXCHANGES


def _net_rate(rate: float, fees: float) -> float:
    return rate * (1 - fees)


def best_exchange(base: str, quote: str) -> Optional[dict]:
    """Retourne l'exchange offrant le meilleur taux net pour la paire base/quote."""
    symbol = f"{base}/{quote}"
    symbol_inv = f"{quote}/{base}"
    best = None

    for name, ex in EXCHANGES.items():
        if symbol in ex["pairs"]:
            rate = _net_rate(ex["pairs"][symbol], ex["fees"])
            inverted = False
        elif symbol_inv in ex["pairs"]:
            rate = _net_rate(1 / ex["pairs"][symbol_inv], ex["fees"])
            inverted = True
        else:
            continue

        if best is None or rate > best["net_rate"]:
            best = {
                "exchange": name,
                "pair": symbol_inv if inverted else symbol,
                "raw_rate": ex["pairs"][symbol_inv if inverted else symbol],
                "net_rate": rate,
                "fees": ex["fees"],
                "liquidity": ex["liquidity"],
                "inverted": inverted,
            }

    return best


def best_route_exchanges(path: list[str]) -> list[dict]:
    """Pour chaque étape du chemin, retourne le meilleur exchange."""
    result = []
    for i in range(len(path) - 1):
        ex = best_exchange(path[i], path[i + 1])
        if ex:
            result.append(ex)
    return result
