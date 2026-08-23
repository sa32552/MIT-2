"""
Schémas x402 conformes à la spec https://x402.org/spec

PaymentRequirements  — contenu du header X-Payment-Requirements (réponse 402)
PaymentPayload       — contenu du header X-Payment (soumis par le client)
SettlementResult     — réponse du facilitateur après règlement
"""
from pydantic import BaseModel
from typing import Literal


class PaymentRequirements(BaseModel):
    scheme: Literal["exact"] = "exact"
    network: str                    # ex: "base-sepolia", "base"
    max_amount_required: str        # montant en unités token (USDC 6 décimales) ex: "1000000" = 1 USDC
    resource: str                   # URL de la ressource protégée
    description: str
    mime_type: str = "application/json"
    pay_to: str                     # adresse EVM du receveur
    required_deadline_seconds: int  # durée de validité du paiement
    asset: str                      # adresse du contrat USDC sur le réseau
    extra: dict = {}


class PaymentPayload(BaseModel):
    x402_version: int = 1
    scheme: Literal["exact"] = "exact"
    network: str
    payload: dict                   # contient signature EIP-712 + authorization


class SettlementResult(BaseModel):
    success: bool
    transaction_hash: str | None = None
    error: str | None = None
    network: str | None = None
