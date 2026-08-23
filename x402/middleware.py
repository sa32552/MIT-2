"""
x402/middleware.py

Dépendance FastAPI qui implémente le flux x402 complet :
  1. Pas de header X-Payment → 402 avec PaymentRequirements
  2. Header présent → vérification EIP-712 + settlement on-chain
  3. Settlement OK → laisse passer la requête

Compatible avec le SDK payments-py de Coinbase (même interface).
"""
import base64
import json
import os
from fastapi import Request, HTTPException
from fastapi.responses import JSONResponse

from x402.schemas import PaymentRequirements
from x402.verifier import decode_payment_header, verify_payment, USDC_ADDRESSES
from x402.settler import settle_payment

# ── Configuration ─────────────────────────────────────────────────────────────

PAYMENT_RECIPIENT   = os.getenv("X402_PAYMENT_RECIPIENT", "0xYourRecipientAddressHere")
PAYMENT_AMOUNT_USDC = os.getenv("X402_AMOUNT_USDC", "1000000")   # 1 USDC (6 décimales)
PAYMENT_NETWORK     = os.getenv("X402_NETWORK", "base-sepolia")
API_BASE_URL        = os.getenv("API_BASE_URL", "http://localhost:8000")


def _build_requirements(resource_path: str) -> PaymentRequirements:
    return PaymentRequirements(
        scheme="exact",
        network=PAYMENT_NETWORK,
        max_amount_required=PAYMENT_AMOUNT_USDC,
        resource=f"{API_BASE_URL}{resource_path}",
        description="Payment required to access the routing API (1 USDC)",
        pay_to=PAYMENT_RECIPIENT,
        required_deadline_seconds=300,
        asset=USDC_ADDRESSES.get(PAYMENT_NETWORK, ""),
    )


def _encode_requirements(req: PaymentRequirements) -> str:
    """Encode les PaymentRequirements en base64 JSON pour le header."""
    return base64.b64encode(req.model_dump_json().encode()).decode()


async def require_x402_payment(request: Request) -> None:
    """
    Dépendance FastAPI.
    - Pas de X-Payment → lève une réponse 402 avec les instructions de paiement.
    - X-Payment présent → vérifie + settle → laisse passer ou 402.

    Usage :
        @app.post("/route", dependencies=[Depends(require_x402_payment)])
    """
    requirements = _build_requirements(request.url.path)
    payment_header = request.headers.get("X-Payment")

    if not payment_header:
        raise HTTPException(
            status_code=402,
            detail={
                "x402_version": 1,
                "error": "X-Payment header required",
                "accepts": [requirements.model_dump()],
            },
            headers={"X-Payment-Requirements": _encode_requirements(requirements)},
        )

    # Décodage
    try:
        payment = decode_payment_header(payment_header)
    except ValueError as e:
        raise HTTPException(status_code=402, detail={"error": str(e)})

    # Vérification locale (signature EIP-712, montant, deadline)
    valid, reason = verify_payment(payment, requirements)
    if not valid:
        raise HTTPException(
            status_code=402,
            detail={"error": f"invalid_payment: {reason}"},
            headers={"X-Payment-Requirements": _encode_requirements(requirements)},
        )

    # Settlement on-chain via facilitateur
    result = await settle_payment(payment)
    if not result.success:
        raise HTTPException(
            status_code=402,
            detail={"error": f"settlement_failed: {result.error}"},
        )
