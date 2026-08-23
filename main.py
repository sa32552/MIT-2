"""
Payment Routes API

Deux modes d'accès :
  - /route  (POST) — protégé x402 : pour agents IA (paiement USDC à la requête)
  - /execute (POST) — protégé X-API-Key : pour clients B2B avec compte
"""
from fastapi import FastAPI, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
import asyncio

from routing import find_best_route
from security.api_keys import require_api_key
from compliance import PaymentRequest as ComplianceRequest, run_compliance_check
from db.session import get_db
from x402 import require_x402_payment
from exchanges import ExchangeManager
from transak import TransakManager

app = FastAPI(
    title="Payment Routes API",
    description="Routage de paiements crypto B2B avec conformité AML et paiement x402 pour agents IA",
    version="3.0.0",
)


# ── Modèles ───────────────────────────────────────────────────────────────────

class RouteRequest(BaseModel):
    amount: float
    currency_from: str
    currency_to: str
    sender_address: str
    receiver_address: str
    chain: str = "base-sepolia"


class ExecuteRequest(RouteRequest):
    route_id: str


# ── Gestion globale des 402 ───────────────────────────────────────────────────

@app.exception_handler(402)
async def payment_required_handler(request: Request, exc):
    """Formate les erreurs 402 avec les instructions x402 complètes."""
    return JSONResponse(
        status_code=402,
        content=exc.detail,
        headers=getattr(exc, "headers", {}) or {},
    )


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post(
    "/route",
    summary="Calcule la route optimale (accès par paiement x402)",
    description="""
Endpoint pour **agents IA** utilisant le protocole x402.

**Flux :**
1. Appel sans `X-Payment` → `402` avec header `X-Payment-Requirements`
2. L'agent paie 1 USDC sur Base Sepolia et re-soumet avec `X-Payment`
3. La route optimale est retournée

**Erreurs :**
- `402` — paiement requis ou invalide
- `403` — adresse sanctionnée (AML/OFAC)
- `503` — fournisseur de conformité indisponible
""",
)
async def route_x402(
    request: RouteRequest,
    _payment: None = Depends(require_x402_payment),
    db: AsyncSession = Depends(get_db),
):
    await run_compliance_check(
        ComplianceRequest(
            sender_address=request.sender_address,
            receiver_address=request.receiver_address,
            chain=request.chain,
            amount_usdc=request.amount,
        ),
        db,
    )
    return await find_best_route(
        request.currency_from.upper(),
        request.currency_to.upper(),
        request.amount,
    )


@app.post(
    "/execute",
    summary="Exécute un paiement (accès par API key B2B)",
    dependencies=[Depends(require_api_key)],
)
async def execute(request: ExecuteRequest, db: AsyncSession = Depends(get_db)):
    await run_compliance_check(
        ComplianceRequest(
            sender_address=request.sender_address,
            receiver_address=request.receiver_address,
            chain=request.chain,
            amount_usdc=request.amount,
        ),
        db,
    )
    return {
        "status": "executed",
        "route_id": request.route_id,
        "sender": request.sender_address,
        "receiver": request.receiver_address,
        "amount_usdc": request.amount,
        "chain": request.chain,
    }


@app.get(
    "/network/coverage",
    summary="Couverture réseau : devises et pays supportés",
    dependencies=[Depends(require_api_key)],
)
async def network_coverage():
    """
    Retourne :
    - Les exchanges actifs et leurs frais (via ccxt)
    - Les devises fiat supportées par Transak (50+ devises)
    - Les pays couverts par Transak
    - Les cryptos supportées
    """
    exchange_mgr = ExchangeManager()
    transak_mgr  = TransakManager()

    try:
        active_exchanges, fiat_currencies, countries, crypto_currencies = await asyncio.gather(
            exchange_mgr.get_active_exchanges(),
            transak_mgr.get_supported_fiat_currencies(),
            transak_mgr.get_supported_countries(),
            transak_mgr.get_supported_crypto_currencies(),
            return_exceptions=True,
        )
        return {
            "exchanges": active_exchanges if not isinstance(active_exchanges, Exception) else [],
            "fiat_currencies": fiat_currencies if not isinstance(fiat_currencies, Exception) else [],
            "countries": countries if not isinstance(countries, Exception) else [],
            "crypto_currencies": crypto_currencies if not isinstance(crypto_currencies, Exception) else [],
        }
    finally:
        await exchange_mgr.close()
