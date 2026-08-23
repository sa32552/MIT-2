"""
x402/verifier.py

Vérifie un paiement x402 selon le schéma "exact" (EIP-3009 TransferWithAuthorization).

Spec : https://x402.org/spec#verification
EIP-3009 : https://eips.ethereum.org/EIPS/eip-3009
"""
import base64
import json
import logging
import time
from eth_account import Account
from eth_account.messages import encode_typed_data

from x402.schemas import PaymentPayload, PaymentRequirements

logger = logging.getLogger(__name__)

USDC_ADDRESSES = {
    "base-sepolia": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
    "base":         "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
}

CHAIN_IDS = {"base-sepolia": 84532, "base": 8453}

# Types EIP-712 pour TransferWithAuthorization (EIP-3009)
# Utilisés avec l'API 3-arguments de encode_typed_data (sans EIP712Domain dans types)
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


def _domain(network: str, verifying_contract: str) -> dict:
    return {
        "name": "USD Coin",
        "version": "2",
        "chainId": CHAIN_IDS[network],
        "verifyingContract": verifying_contract,
    }


def decode_payment_header(header_value: str) -> PaymentPayload:
    """Décode le header X-Payment (base64 JSON)."""
    try:
        decoded = base64.b64decode(header_value).decode()
        data = json.loads(decoded)
        return PaymentPayload(**data)
    except Exception as e:
        raise ValueError(f"Invalid X-Payment header: {e}")


def verify_payment(
    payment: PaymentPayload,
    requirements: PaymentRequirements,
) -> tuple[bool, str]:
    """
    Vérifie réseau, montant, destinataire, deadline et signature EIP-712.
    Retourne (is_valid, reason).
    """
    if payment.network != requirements.network:
        return False, f"network_mismatch: got {payment.network}, expected {requirements.network}"

    authorization = payment.payload.get("authorization", {})

    try:
        value = int(authorization.get("value", 0))
    except (ValueError, TypeError):
        return False, "invalid_value"

    if value < int(requirements.max_amount_required):
        return False, f"insufficient_amount: {value} < {requirements.max_amount_required}"

    if authorization.get("to", "").lower() != requirements.pay_to.lower():
        return False, "wrong_recipient"

    now = int(time.time())
    valid_before = int(authorization.get("validBefore", 0))
    if now >= valid_before:
        return False, "payment_expired"

    usdc_address = USDC_ADDRESSES.get(requirements.network)
    if not usdc_address:
        return False, f"unsupported_network: {requirements.network}"

    try:
        domain = _domain(requirements.network, usdc_address)
        message = {
            "from":        authorization["from"],
            "to":          authorization["to"],
            "value":       int(authorization["value"]),
            "validAfter":  int(authorization["validAfter"]),
            "validBefore": int(authorization["validBefore"]),
            "nonce":       bytes.fromhex(authorization["nonce"].replace("0x", "")),
        }
        # API 3-arguments : EIP712Domain est inféré depuis domain_data
        encoded = encode_typed_data(
            domain_data=domain,
            message_types=EIP3009_TYPES,
            message_data=message,
        )
        recovered = Account.recover_message(encoded, signature=payment.payload["signature"])
    except Exception as e:
        logger.warning("Signature verification error: %s", e)
        return False, f"signature_error: {e}"

    if recovered.lower() != authorization["from"].lower():
        return False, f"signer_mismatch: recovered {recovered}"

    return True, "ok"
