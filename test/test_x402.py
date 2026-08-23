"""
test/test_x402.py

Tests du flux x402 complet :
  1. Appel sans X-Payment → 402 + PaymentRequirements
  2. Paiements invalides (montant, destinataire, expiration, réseau, signature) → 402
  3. Paiement valide + settlement OK → 200
  4. Paiement valide + settlement échoué → 402
  5. Flux agent complet (simulation lambda_agent)

Réseau de test : Base Sepolia (chain_id=84532)
USDC Base Sepolia : 0x036CbD53842c5426634e7929541eC2318f3dCF7e
"""
import base64
import json
import time
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data
from httpx import AsyncClient, ASGITransport

from main import app
from x402.schemas import PaymentPayload, SettlementResult
from x402.verifier import USDC_ADDRESSES

# ── Constantes Base Sepolia ───────────────────────────────────────────────────

NETWORK      = "base-sepolia"
CHAIN_ID     = 84532
USDC_ADDRESS = USDC_ADDRESSES[NETWORK]
RECIPIENT    = "0x1234567890123456789012345678901234567890"
AMOUNT       = "1000000"  # 1 USDC (6 décimales)

TEST_PRIVATE_KEY = "0x" + "a" * 64
TEST_ACCOUNT     = Account.from_key(TEST_PRIVATE_KEY)

ROUTE_BODY = {
    "amount": 1.0,
    "currency_from": "BTC",
    "currency_to": "USDT",
    "sender_address": TEST_ACCOUNT.address,
    "receiver_address": "0x0000000000000000000000000000000000000001",
    "chain": NETWORK,
}

EIP3009_TYPES = {
    "TransferWithAuthorization": [
        {"name": "from",        "type": "address"},
        {"name": "to",          "type": "address"},
        {"name": "value",       "type": "uint256"},
        {"name": "validAfter",  "type": "uint256"},
        {"name": "validBefore", "type": "uint256"},
        {"name": "nonce",       "type": "bytes32"},
    ]
}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _sign_authorization(private_key: str, to: str, value: int, valid_after: int, valid_before: int) -> dict:
    account = Account.from_key(private_key)
    nonce   = "0x" + uuid.uuid4().hex.zfill(64)
    domain  = {"name": "USD Coin", "version": "2", "chainId": CHAIN_ID, "verifyingContract": USDC_ADDRESS}
    message = {
        "from":        account.address,
        "to":          to,
        "value":       value,
        "validAfter":  valid_after,
        "validBefore": valid_before,
        "nonce":       bytes.fromhex(nonce.replace("0x", "")),
    }
    encoded = encode_typed_data(domain_data=domain, message_types=EIP3009_TYPES, message_data=message)
    signed  = Account.sign_message(encoded, private_key=private_key)
    return {
        "authorization": {
            "from": account.address, "to": to,
            "value": str(value), "validAfter": str(valid_after),
            "validBefore": str(valid_before), "nonce": nonce,
        },
        "signature": signed.signature.hex(),
    }


def _make_payment_header(
    to: str = RECIPIENT,
    value: int = int(AMOUNT),
    network: str = NETWORK,
    offset_before: int = 300,
    private_key: str = TEST_PRIVATE_KEY,
) -> str:
    now     = int(time.time())
    payload = _sign_authorization(private_key, to, value, now - 60, now + offset_before)
    payment = {"x402_version": 1, "scheme": "exact", "network": network, "payload": payload}
    return base64.b64encode(json.dumps(payment).encode()).decode()


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# Patch direct des constantes du module (monkeypatch.setenv ne recharge pas les vars déjà lues)
@pytest.fixture(autouse=True)
def patch_x402_config():
    """Patch les constantes x402 et neutralise la DB (absente en CI)."""
    with (
        patch("x402.middleware.PAYMENT_RECIPIENT",   RECIPIENT),
        patch("x402.middleware.PAYMENT_AMOUNT_USDC", AMOUNT),
        patch("x402.middleware.PAYMENT_NETWORK",     NETWORK),
        patch("compliance.FAIL_OPEN",                True),
        patch("compliance._write_log",               new=AsyncMock()),
    ):
        yield


# ── Tests : réponse 402 initiale ──────────────────────────────────────────────

@pytest.mark.anyio
async def test_route_without_payment_returns_402(client):
    r = await client.post("/route", json=ROUTE_BODY)

    assert r.status_code == 402
    body = r.json()
    assert body["x402_version"] == 1
    assert "accepts" in body
    assert body["accepts"][0]["network"] == NETWORK
    assert body["accepts"][0]["max_amount_required"] == AMOUNT
    assert "X-Payment-Requirements" in r.headers


@pytest.mark.anyio
async def test_402_requirements_are_decodable(client):
    r = await client.post("/route", json=ROUTE_BODY)
    assert r.status_code == 402

    decoded = json.loads(base64.b64decode(r.headers["X-Payment-Requirements"]).decode())
    assert decoded["pay_to"] == RECIPIENT
    assert decoded["asset"] == USDC_ADDRESS
    assert decoded["network"] == NETWORK


# ── Tests : paiements invalides ───────────────────────────────────────────────

@pytest.mark.anyio
async def test_payment_wrong_amount_returns_402(client):
    header = _make_payment_header(value=500_000)  # 0.5 USDC < 1 USDC requis
    r = await client.post("/route", json=ROUTE_BODY, headers={"X-Payment": header})

    assert r.status_code == 402
    assert "insufficient_amount" in r.json()["error"]


@pytest.mark.anyio
async def test_payment_wrong_recipient_returns_402(client):
    header = _make_payment_header(to="0x000000000000000000000000000000000000dead")
    r = await client.post("/route", json=ROUTE_BODY, headers={"X-Payment": header})

    assert r.status_code == 402
    assert "wrong_recipient" in r.json()["error"]


@pytest.mark.anyio
async def test_payment_expired_returns_402(client):
    header = _make_payment_header(offset_before=-10)  # expiré il y a 10s
    r = await client.post("/route", json=ROUTE_BODY, headers={"X-Payment": header})

    assert r.status_code == 402
    assert "payment_expired" in r.json()["error"]


@pytest.mark.anyio
async def test_payment_wrong_network_returns_402(client):
    # Signe sur base mainnet mais soumet comme base-sepolia → network_mismatch
    now     = int(time.time())
    payload = _sign_authorization(TEST_PRIVATE_KEY, RECIPIENT, int(AMOUNT), now - 60, now + 300)
    payment = {"x402_version": 1, "scheme": "exact", "network": "base", "payload": payload}
    header  = base64.b64encode(json.dumps(payment).encode()).decode()

    r = await client.post("/route", json=ROUTE_BODY, headers={"X-Payment": header})
    assert r.status_code == 402
    assert "network_mismatch" in r.json()["error"]


@pytest.mark.anyio
async def test_payment_invalid_signature_returns_402(client):
    # Signe avec une clé différente puis remplace l'adresse "from" pour tromper la vérification
    other_key = "0x" + "b" * 64
    header    = _make_payment_header(private_key=other_key)
    decoded   = json.loads(base64.b64decode(header).decode())
    decoded["payload"]["authorization"]["from"] = TEST_ACCOUNT.address  # adresse incorrecte
    tampered  = base64.b64encode(json.dumps(decoded).encode()).decode()

    r = await client.post("/route", json=ROUTE_BODY, headers={"X-Payment": tampered})
    assert r.status_code == 402
    assert "signer_mismatch" in r.json()["error"]


@pytest.mark.anyio
async def test_malformed_payment_header_returns_402(client):
    r = await client.post("/route", json=ROUTE_BODY, headers={"X-Payment": "not-valid-base64!!"})
    assert r.status_code == 402


# ── Tests : paiement valide ───────────────────────────────────────────────────

@pytest.mark.anyio
async def test_valid_payment_with_successful_settlement_returns_200(client):
    header      = _make_payment_header()
    mock_result = SettlementResult(success=True, transaction_hash="0xabc123", network=NETWORK)

    with patch("x402.middleware.settle_payment", new=AsyncMock(return_value=mock_result)):
        r = await client.post("/route", json=ROUTE_BODY, headers={"X-Payment": header})

    assert r.status_code == 200
    data = r.json()
    assert "path" in data
    assert data["currency_from"] == "BTC"
    assert data["currency_to"] == "USDT"
    assert data["converted_amount"] > 0


@pytest.mark.anyio
async def test_valid_payment_with_failed_settlement_returns_402(client):
    header      = _make_payment_header()
    mock_result = SettlementResult(success=False, error="facilitator_timeout")

    with patch("x402.middleware.settle_payment", new=AsyncMock(return_value=mock_result)):
        r = await client.post("/route", json=ROUTE_BODY, headers={"X-Payment": header})

    assert r.status_code == 402
    assert "settlement_failed" in r.json()["error"]


# ── Test : flux agent complet ─────────────────────────────────────────────────

@pytest.mark.anyio
async def test_agent_full_flow(client):
    """
    Simule le comportement complet d'un agent Bedrock :
      1. Appel initial → 402
      2. Lecture des requirements depuis X-Payment-Requirements
      3. Signature EIP-3009 et re-soumission
      4. Réception de la route
    """
    mock_result = SettlementResult(success=True, transaction_hash="0xdeadbeef", network=NETWORK)

    with patch("x402.middleware.settle_payment", new=AsyncMock(return_value=mock_result)):
        # Étape 1
        r1 = await client.post("/route", json=ROUTE_BODY)
        assert r1.status_code == 402

        # Étape 2
        requirements = json.loads(base64.b64decode(r1.headers["X-Payment-Requirements"]).decode())
        assert requirements["pay_to"] == RECIPIENT

        # Étape 3
        payment_header = _make_payment_header(
            to=requirements["pay_to"],
            value=int(requirements["max_amount_required"]),
            network=requirements["network"],
        )

        # Étape 4
        r2 = await client.post("/route", json=ROUTE_BODY, headers={"X-Payment": payment_header})
        assert r2.status_code == 200
        assert "path" in r2.json()
