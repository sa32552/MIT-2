"""
test/test_route.py

Tests des endpoints /health, /route (x402) et /execute (API key).
"""
import pytest
from unittest.mock import AsyncMock, patch
from httpx import AsyncClient, ASGITransport

from main import app
from x402.schemas import SettlementResult

API_KEY = "dev-key-123"
HEADERS_API_KEY = {"X-API-Key": API_KEY}

ROUTE_BODY = {
    "amount": 1,
    "currency_from": "BTC",
    "currency_to": "USDT",
    "sender_address": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa1",
    "receiver_address": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa2",
    "chain": "base-sepolia",
}

EXECUTE_BODY = {**ROUTE_BODY, "route_id": "test-route-001"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# ── /health ───────────────────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_health(client):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


# ── /route (protégé x402) ─────────────────────────────────────────────────────

@pytest.mark.anyio
async def test_route_without_payment_returns_402(client):
    """/route sans X-Payment retourne 402."""
    r = await client.post("/route", json=ROUTE_BODY)
    assert r.status_code == 402
    assert "accepts" in r.json()


@pytest.mark.anyio
async def test_route_with_valid_payment_returns_200(client):
    """/route avec paiement valide retourne la route optimale."""
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
    from test_x402 import _make_payment_header, RECIPIENT, AMOUNT, NETWORK
    from unittest.mock import patch

    mock_result = SettlementResult(success=True, transaction_hash="0xabc", network=NETWORK)

    with (
        patch("x402.middleware.PAYMENT_RECIPIENT",   RECIPIENT),
        patch("x402.middleware.PAYMENT_AMOUNT_USDC", AMOUNT),
        patch("x402.middleware.PAYMENT_NETWORK",     NETWORK),
        patch("compliance.FAIL_OPEN",                True),
        patch("compliance._write_log",               new=AsyncMock()),
        patch("x402.middleware.settle_payment",      new=AsyncMock(return_value=mock_result)),
        patch("routing.ExchangeManager") as MockExMgr,
        patch("routing.TransakManager"),
        patch("routing._build_graph_live", side_effect=Exception("no live")),
        patch("routing._get_exchange_fees", new=AsyncMock(return_value=[])),
        patch("routing._get_transak_fees",  new=AsyncMock(return_value=None)),
    ):
        MockExMgr.return_value.close = AsyncMock()
        header = _make_payment_header()
        r = await client.post("/route", json=ROUTE_BODY, headers={"X-Payment": header})

    assert r.status_code == 200
    data = r.json()
    assert data["path"] == ["BTC", "USDT"]
    assert "fees" in data


# ── /execute (protégé API key) ────────────────────────────────────────────────

@pytest.mark.anyio
async def test_execute_no_api_key_returns_401(client):
    r = await client.post("/execute", json=EXECUTE_BODY)
    assert r.status_code == 401


@pytest.mark.anyio
async def test_execute_invalid_api_key_returns_401(client):
    r = await client.post("/execute", json=EXECUTE_BODY, headers={"X-API-Key": "wrong"})
    assert r.status_code == 401


@pytest.mark.anyio
async def test_execute_valid_api_key_returns_200(client):
    with (
        patch("compliance.FAIL_OPEN", True),
        patch("compliance._write_log", new=AsyncMock()),
    ):
        r = await client.post("/execute", json=EXECUTE_BODY, headers=HEADERS_API_KEY)
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "executed"
    assert data["route_id"] == "test-route-001"


@pytest.mark.anyio
async def test_execute_unknown_currency_still_executes(client):
    """
    /execute ne calcule pas de route — il exécute directement.
    Une devise inconnue ne bloque pas l'exécution.
    """
    body = {**EXECUTE_BODY, "currency_from": "XYZ"}
    with (
        patch("compliance.FAIL_OPEN", True),
        patch("compliance._write_log", new=AsyncMock()),
    ):
        r = await client.post("/execute", json=body, headers=HEADERS_API_KEY)
    assert r.status_code == 200
