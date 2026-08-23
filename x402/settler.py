"""
x402/settler.py

Soumet le paiement vérifié au facilitateur pour règlement on-chain.

Facilitateur Coinbase (testnet) : https://x402.org/facilitator
Le facilitateur reçoit la signature EIP-3009, soumet la tx USDC on-chain
et retourne le hash de transaction.

Spec : https://x402.org/spec#settlement
"""
import os
import logging
import httpx
from x402.schemas import PaymentPayload, SettlementResult

logger = logging.getLogger(__name__)

FACILITATOR_URL = os.getenv(
    "X402_FACILITATOR_URL",
    "https://x402.org/facilitator",
)
TIMEOUT_S = float(os.getenv("X402_SETTLEMENT_TIMEOUT_S", "10"))


async def settle_payment(payment: PaymentPayload) -> SettlementResult:
    """
    Envoie la preuve de paiement au facilitateur pour règlement on-chain.
    Retourne un SettlementResult avec le hash de transaction.
    """
    payload = {
        "x402Version": payment.x402_version,
        "scheme":      payment.scheme,
        "network":     payment.network,
        "payload":     payment.payload,
    }

    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        try:
            resp = await client.post(f"{FACILITATOR_URL}/settle", json=payload)
            resp.raise_for_status()
            data = resp.json()
            return SettlementResult(
                success=data.get("success", False),
                transaction_hash=data.get("txHash"),
                network=payment.network,
            )
        except httpx.TimeoutException:
            logger.error("x402 facilitator timeout")
            return SettlementResult(success=False, error="facilitator_timeout")
        except httpx.HTTPStatusError as e:
            logger.error("x402 facilitator error: %s", e.response.status_code)
            return SettlementResult(success=False, error=f"facilitator_http_{e.response.status_code}")
        except Exception as e:
            logger.error("x402 settlement unexpected error: %s", e)
            return SettlementResult(success=False, error=str(e))
