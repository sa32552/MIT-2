"""
lambda_agent.py

Simule un agent AWS Bedrock AgentCore qui :
  1. Appelle POST /route
  2. Reçoit un 402 avec les instructions de paiement x402
  3. Signe une autorisation EIP-3009 (TransferWithAuthorization)
  4. Re-soumet la requête avec le header X-Payment
  5. Retourne la réponse de routage à l'orchestrateur Bedrock

En production, l'étape 3 est gérée par AgentCore Payments qui :
  - Gère le wallet de l'agent (clé privée dans AWS Secrets Manager)
  - Signe automatiquement les autorisations EIP-3009
  - Suit le solde USDC de l'agent

Ref : https://docs.aws.amazon.com/bedrock/latest/userguide/agentcore-payments.html
"""
import base64
import json
import os
import time
import uuid
import httpx
from eth_account import Account
from eth_account.messages import encode_typed_data

API_URL           = os.getenv("API_URL", "http://localhost:8000")
AGENT_PRIVATE_KEY = os.getenv("AGENT_PRIVATE_KEY", "")

CHAIN_IDS = {"base-sepolia": 84532, "base": 8453}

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


def _sign_transfer_authorization(
    private_key: str,
    usdc_address: str,
    chain_id: int,
    to: str,
    value: int,
    valid_after: int,
    valid_before: int,
) -> dict:
    account = Account.from_key(private_key)
    nonce = "0x" + uuid.uuid4().hex.zfill(64)

    domain = {
        "name": "USD Coin",
        "version": "2",
        "chainId": chain_id,
        "verifyingContract": usdc_address,
    }
    message = {
        "from":        account.address,
        "to":          to,
        "value":       value,
        "validAfter":  valid_after,
        "validBefore": valid_before,
        "nonce":       bytes.fromhex(nonce.replace("0x", "")),
    }
    encoded = encode_typed_data(
        domain_data=domain,
        message_types=EIP3009_TYPES,
        message_data=message,
    )
    signed = Account.sign_message(encoded, private_key=private_key)

    return {
        "authorization": {
            "from":        account.address,
            "to":          to,
            "value":       str(value),
            "validAfter":  str(valid_after),
            "validBefore": str(valid_before),
            "nonce":       nonce,
        },
        "signature": signed.signature.hex(),
    }


def _build_payment_header(requirements: dict, private_key: str) -> str:
    network = requirements["network"]
    now     = int(time.time())

    payload = _sign_transfer_authorization(
        private_key=private_key,
        usdc_address=requirements["asset"],
        chain_id=CHAIN_IDS[network],
        to=requirements["pay_to"],
        value=int(requirements["max_amount_required"]),
        valid_after=now - 60,
        valid_before=now + requirements["required_deadline_seconds"],
    )

    payment = {"x402_version": 1, "scheme": "exact", "network": network, "payload": payload}
    return base64.b64encode(json.dumps(payment).encode()).decode()


def handler(event: dict, context) -> dict:
    """
    Point d'entrée Lambda.

    event = {
        "amount": 100,
        "currency_from": "BTC",
        "currency_to": "USDC",
        "sender_address": "0x...",
        "receiver_address": "0x...",
        "chain": "base-sepolia"
    }
    """
    if not AGENT_PRIVATE_KEY:
        return {"statusCode": 500, "body": "AGENT_PRIVATE_KEY not configured"}

    body = {
        "amount":           event.get("amount", 1),
        "currency_from":    event.get("currency_from", "BTC"),
        "currency_to":      event.get("currency_to", "USDC"),
        "sender_address":   event.get("sender_address", Account.from_key(AGENT_PRIVATE_KEY).address),
        "receiver_address": event.get("receiver_address", "0x0000000000000000000000000000000000000001"),
        "chain":            event.get("chain", "base-sepolia"),
    }

    with httpx.Client(timeout=15) as client:
        # Étape 1 : appel initial sans paiement
        resp = client.post(f"{API_URL}/route", json=body)

        if resp.status_code != 402:
            return {"statusCode": resp.status_code, "body": resp.json()}

        # Étape 2 : extraction des requirements
        raw = resp.headers.get("X-Payment-Requirements", "")
        if not raw:
            return {"statusCode": 502, "body": "Missing X-Payment-Requirements header"}

        requirements = json.loads(base64.b64decode(raw).decode())

        # Étape 3 : signature EIP-3009
        payment_header = _build_payment_header(requirements, AGENT_PRIVATE_KEY)

        # Étape 4 : re-soumission avec paiement
        resp2 = client.post(f"{API_URL}/route", json=body, headers={"X-Payment": payment_header})
        return {"statusCode": resp2.status_code, "body": resp2.json()}
