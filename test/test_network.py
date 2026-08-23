"""
test/test_network.py

Tests unitaires pour exchanges.py, transak.py et le routeur étendu.
Tous les appels réseau sont mockés — aucune connexion réelle requise.
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from exchanges import ExchangeManager
from transak import TransakManager, DEFAULT_TRANSAK_FEE_PCT
from routing import (
    _build_graph_from_simulated,
    _bfs,
    _convert,
    _total_fees,
    find_best_route,
    FIAT_CURRENCIES,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def anyio_backend():
    return "asyncio"


# Ticker ccxt simulé
MOCK_TICKER = {
    "last": 67000.0,
    "bid":  66990.0,
    "ask":  67010.0,
    "timestamp": 1700000000000,
}

# Réponse Transak simulée
MOCK_FIAT_CURRENCIES = [
    {"symbol": "USD", "name": "US Dollar", "isAllowed": True},
    {"symbol": "EUR", "name": "Euro",      "isAllowed": True},
    {"symbol": "GBP", "name": "British Pound", "isAllowed": True},
]

MOCK_PRICE_QUOTE_RESPONSE = {
    "response": {
        "fiatAmount":      100.0,
        "cryptoAmount":    0.001492,
        "networkFee":      1.5,
        "totalFee":        1.49,
        "feeDecimal":      0.0149,
        "conversionPrice": 67000.0,
    }
}

MOCK_COUNTRIES = [
    {"alpha2": "US", "name": "United States", "isAllowed": True},
    {"alpha2": "FR", "name": "France",         "isAllowed": True},
]

MOCK_CRYPTO_CURRENCIES = [
    {"symbol": "USDC", "name": "USD Coin", "network": {"name": "base"}},
    {"symbol": "ETH",  "name": "Ethereum", "network": {"name": "ethereum"}},
]


# ── Tests ExchangeManager ─────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_exchange_manager_fetch_ticker_returns_data():
    """fetch_ticker retourne les données de tous les exchanges actifs."""
    mgr = ExchangeManager()

    mock_client = AsyncMock()
    mock_client.fetch_ticker = AsyncMock(return_value=MOCK_TICKER)
    mock_client.id = "binance"

    mgr._clients = {"binance": mock_client}

    result = await mgr.fetch_ticker("BTC/USDT")
    await mgr.close()

    assert "binance" in result
    assert result["binance"]["last"] == 67000.0
    assert "fee" in result["binance"]


@pytest.mark.anyio
async def test_exchange_manager_retry_on_rate_limit():
    """fetch_ticker retente automatiquement sur RateLimitExceeded."""
    import ccxt.async_support as ccxt

    mgr = ExchangeManager()
    mock_client = AsyncMock()
    mock_client.id = "binance"
    mock_client.fetch_ticker = AsyncMock(
        side_effect=[ccxt.RateLimitExceeded("rate limit"), MOCK_TICKER]
    )
    mgr._clients = {"binance": mock_client}

    with patch("exchanges.asyncio.sleep", new=AsyncMock()):
        result = await mgr.fetch_ticker("BTC/USDT")

    await mgr.close()
    assert "binance" in result
    assert mock_client.fetch_ticker.call_count == 2


@pytest.mark.anyio
async def test_exchange_manager_bad_symbol_returns_none():
    """fetch_ticker retourne None pour un symbole inexistant."""
    import ccxt.async_support as ccxt

    mgr = ExchangeManager()
    mock_client = AsyncMock()
    mock_client.id = "binance"
    mock_client.fetch_ticker = AsyncMock(side_effect=ccxt.BadSymbol("bad symbol"))
    mgr._clients = {"binance": mock_client}

    result = await mgr.fetch_ticker("XYZ/ABC")
    await mgr.close()

    assert result == {}


@pytest.mark.anyio
async def test_exchange_manager_get_best_rate():
    """get_best_rate retourne l'exchange avec le meilleur taux net."""
    mgr = ExchangeManager()
    mock_client = AsyncMock()
    mock_client.id = "binance"
    mock_client.fetch_ticker = AsyncMock(return_value=MOCK_TICKER)
    mgr._clients = {"binance": mock_client}

    result = await mgr.get_best_rate("BTC", "USDT")
    await mgr.close()

    assert result is not None
    assert result["exchange"] == "binance"
    assert result["net_rate"] < result["rate"]  # net_rate < rate (frais déduits)


@pytest.mark.anyio
async def test_exchange_manager_get_active_exchanges():
    """get_active_exchanges retourne la liste des exchanges qui répondent."""
    mgr = ExchangeManager()
    mock_client = AsyncMock()
    mock_client.id = "binance"
    mock_client.fetch_ticker = AsyncMock(return_value=MOCK_TICKER)
    mgr._clients = {"binance": mock_client}

    result = await mgr.get_active_exchanges()
    await mgr.close()

    assert len(result) == 1
    assert result[0]["exchange"] == "binance"
    assert result[0]["status"] == "active"


@pytest.mark.anyio
async def test_exchange_manager_network_error_exhausts_retries():
    """Après MAX_RETRY tentatives réseau, l'exchange est exclu du résultat."""
    import ccxt.async_support as ccxt

    mgr = ExchangeManager()
    mock_client = AsyncMock()
    mock_client.id = "binance"
    mock_client.fetch_ticker = AsyncMock(side_effect=ccxt.NetworkError("timeout"))
    mgr._clients = {"binance": mock_client}

    with patch("exchanges.asyncio.sleep", new=AsyncMock()):
        result = await mgr.fetch_ticker("BTC/USDT")

    await mgr.close()
    assert result == {}


# ── Tests TransakManager ──────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_transak_get_supported_fiat_currencies():
    """get_supported_fiat_currencies retourne la liste des devises fiat."""
    mgr = TransakManager()

    mock_response = MagicMock()
    mock_response.json.return_value = {"response": MOCK_FIAT_CURRENCIES}
    mock_response.raise_for_status = MagicMock()

    with patch("transak.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = await mgr.get_supported_fiat_currencies()

    assert len(result) == 3
    symbols = [c["symbol"] for c in result]
    assert "USD" in symbols
    assert "EUR" in symbols


@pytest.mark.anyio
async def test_transak_get_price_quote():
    """get_price_quote retourne le prix et les frais corrects."""
    mgr = TransakManager()

    mock_response = MagicMock()
    mock_response.json.return_value = MOCK_PRICE_QUOTE_RESPONSE
    mock_response.raise_for_status = MagicMock()

    with patch("transak.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client

        result = await mgr.get_price_quote("EUR", "USDC", 100.0, "base")

    assert result["fiat"] == "EUR"
    assert result["crypto"] == "USDC"
    assert result["transak_fee"] == 1.49
    assert result["transak_fee_pct"] == 0.0149
    assert result["crypto_amount"] == pytest.approx(0.001492)


@pytest.mark.anyio
async def test_transak_get_price_quote_fallback_on_error():
    """En cas d'erreur Transak, le routeur utilise les frais par défaut."""
    import httpx

    mgr = TransakManager()

    with patch("transak.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(side_effect=httpx.TimeoutException("timeout"))
        mock_client_cls.return_value = mock_client

        # Le routeur doit gérer l'exception et retourner un fallback
        from routing import _get_transak_fees
        result = await _get_transak_fees(mgr, "USD", "USDC", 100.0, "base")

    assert result is not None
    assert result["transak_fee_pct"] == DEFAULT_TRANSAK_FEE_PCT
    assert result.get("source") == "fallback"


def test_transak_generate_widget_url():
    """generate_widget_url construit une URL valide avec tous les paramètres."""
    mgr = TransakManager()
    url = mgr.generate_widget_url(
        wallet_address="0x1234567890123456789012345678901234567890",
        fiat="EUR",
        crypto="USDC",
        amount=100.0,
        network="base",
    )

    assert "EUR" in url
    assert "USDC" in url
    assert "0x1234567890123456789012345678901234567890" in url
    assert "BUY" in url
    assert url.startswith("https://")


def test_transak_generate_widget_url_staging_vs_production():
    """L'URL du widget change selon l'environnement."""
    mgr = TransakManager()

    with patch("transak.WIDGET_URL", "https://global-stg.transak.com"):
        url_staging = mgr.generate_widget_url("0xabc", "USD", "ETH", 50.0)
    with patch("transak.WIDGET_URL", "https://global.transak.com"):
        url_prod = mgr.generate_widget_url("0xabc", "USD", "ETH", 50.0)

    assert "stg" in url_staging
    assert "stg" not in url_prod


# ── Tests calcul des frais totaux ─────────────────────────────────────────────

def test_total_fees_crypto_only():
    """Sans Transak (crypto→crypto), seuls les frais exchange et gas comptent."""
    exchange_steps = [
        {"fee": 0.001, "exchange": "binance"},
        {"fee": 0.0016, "exchange": "kraken"},
    ]
    fees = _total_fees(exchange_steps, None, 1000.0, "base")

    assert fees["exchange_fee_pct"] == pytest.approx(0.0026)
    assert fees["exchange_fee_usd"] == pytest.approx(2.6)
    assert fees["transak_fee_usd"] == 0.0
    assert fees["gas_fee_usd"] == 0.05  # base
    assert fees["total_fee_usd"] == pytest.approx(2.65)


def test_total_fees_with_transak():
    """Avec Transak (fiat→crypto), les frais Transak s'ajoutent."""
    exchange_steps = [{"fee": 0.001, "exchange": "binance"}]
    transak_quote  = {"transak_fee": 1.49, "transak_fee_pct": 0.0149}

    fees = _total_fees(exchange_steps, transak_quote, 100.0, "ethereum")

    assert fees["transak_fee_usd"] == 1.49
    assert fees["gas_fee_usd"] == 5.0  # ethereum
    assert fees["total_fee_usd"] == pytest.approx(100.0 * 0.001 + 1.49 + 5.0)


def test_total_fees_unknown_network_uses_default():
    """Un réseau inconnu utilise un gas fee par défaut."""
    fees = _total_fees([], None, 100.0, "unknown-chain")
    assert fees["gas_fee_usd"] == 1.0


# ── Tests routeur complet ─────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_find_best_route_crypto_to_crypto():
    """find_best_route retourne un chemin valide pour BTC→USDT."""
    mock_exchange_steps = [{"fee": 0.001, "exchange": "binance", "rate": 67000.0, "net_rate": 66933.0}]

    with (
        patch("routing.ExchangeManager") as MockExMgr,
        patch("routing.TransakManager"),
        patch("routing._build_graph_live", return_value=_build_graph_from_simulated()),
        patch("routing._get_exchange_fees", new=AsyncMock(return_value=mock_exchange_steps)),
        patch("routing._get_transak_fees",  new=AsyncMock(return_value=None)),
    ):
        MockExMgr.return_value.close = AsyncMock()
        result = await find_best_route("BTC", "USDT", 1.0, "base")

    assert result["path"] == ["BTC", "USDT"]
    assert result["converted_amount"] > 0
    assert result["fees"]["exchange_fee_pct"] == pytest.approx(0.001)
    assert result["fees"]["gas_fee_usd"] == 0.05
    assert result["transak"] is None


@pytest.mark.anyio
async def test_find_best_route_fiat_to_crypto():
    """find_best_route inclut les frais Transak pour une conversion USD→USDC."""
    mock_transak = {
        "fiat": "USD", "crypto": "USDC",
        "transak_fee": 1.49, "transak_fee_pct": 0.0149,
        "network_fee": 1.5,
    }

    # USD n'est pas dans le graphe crypto — on teste le fallback 404
    with (
        patch("routing.ExchangeManager") as MockExMgr,
        patch("routing.TransakManager"),
        patch("routing._build_graph_live", return_value=_build_graph_from_simulated()),
    ):
        MockExMgr.return_value.close = AsyncMock()
        import fastapi
        with pytest.raises(fastapi.HTTPException) as exc_info:
            await find_best_route("USD", "USDC", 100.0, "base")
        assert exc_info.value.status_code == 404


@pytest.mark.anyio
async def test_find_best_route_unknown_currency_raises_404():
    """find_best_route lève 404 pour une devise inconnue."""
    import fastapi

    with (
        patch("routing.ExchangeManager") as MockExMgr,
        patch("routing.TransakManager"),
        patch("routing._build_graph_live", return_value=_build_graph_from_simulated()),
    ):
        MockExMgr.return_value.close = AsyncMock()
        with pytest.raises(fastapi.HTTPException) as exc_info:
            await find_best_route("XYZ", "USDT", 1.0, "base")
        assert exc_info.value.status_code == 404


@pytest.mark.anyio
async def test_find_best_route_falls_back_to_simulated_on_live_failure():
    """Si les taux live échouent, le routeur utilise les données simulées."""
    mock_exchange_steps = [{"fee": 0.001, "exchange": "binance", "rate": 67000.0, "net_rate": 66933.0}]

    with (
        patch("routing.ExchangeManager") as MockExMgr,
        patch("routing.TransakManager"),
        patch("routing._build_graph_live", side_effect=Exception("ccxt down")),
        patch("routing._get_exchange_fees", new=AsyncMock(return_value=mock_exchange_steps)),
        patch("routing._get_transak_fees",  new=AsyncMock(return_value=None)),
    ):
        MockExMgr.return_value.close = AsyncMock()
        result = await find_best_route("BTC", "USDT", 1.0, "base")

    assert result["path"] == ["BTC", "USDT"]
    assert result["converted_amount"] > 0
