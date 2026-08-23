"""
compliance.py — Vérification AML/sanctions avant chaque transaction.

Fournisseurs :
  1. Chainlink ACE  — validation on-chain (OFAC, FATF, listes sanctions)
  2. TRM Labs       — screening étendu sur 190+ blockchains

AVERTISSEMENT SÉCURITÉ :
  - Ne jamais logger les noms, emails, documents ou toute PII client.
  - Les clés API (CHAINLINK_ACE_API_KEY, TRM_LABS_API_KEY) ne doivent
    jamais apparaître dans les logs ni dans les réponses HTTP.
  - En cas d'erreur fournisseur, la décision par défaut est PROVIDER_ERROR
    (fail-open configurable via COMPLIANCE_FAIL_OPEN=true pour les tests).
"""
import os
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db
from db.models import ComplianceLog, ComplianceStatus

logger = logging.getLogger(__name__)

# ── Configuration ─────────────────────────────────────────────────────────────

ACE_API_KEY   = os.getenv("CHAINLINK_ACE_API_KEY", "")
ACE_BASE_URL  = os.getenv("CHAINLINK_ACE_BASE_URL", "https://ace.chainlink.io/api/v1")

TRM_API_KEY   = os.getenv("TRM_LABS_API_KEY", "")
TRM_BASE_URL  = os.getenv("TRM_LABS_BASE_URL", "https://api.trmlabs.com/public/v2")

# fail-open = True → autorise si le fournisseur est indisponible (tests uniquement)
FAIL_OPEN     = os.getenv("COMPLIANCE_FAIL_OPEN", "false").lower() == "true"
TIMEOUT_S     = float(os.getenv("COMPLIANCE_TIMEOUT_S", "5"))


# ── Modèle de requête de conformité ───────────────────────────────────────────

@dataclass
class PaymentRequest:
    sender_address: str
    receiver_address: str
    chain: str          # ex: "ethereum", "polygon"
    amount_usdc: float


# ── Client Chainlink ACE ──────────────────────────────────────────────────────

async def _check_chainlink_ace(req: PaymentRequest) -> tuple[ComplianceStatus, str]:
    """
    Appelle l'API REST Chainlink ACE pour valider les deux adresses.
    Retourne (status, reason).
    Doc: https://docs.chain.link/data-feeds/ace
    """
    if not ACE_API_KEY:
        logger.warning("CHAINLINK_ACE_API_KEY not set — skipping ACE check")
        return ComplianceStatus.PROVIDER_ERROR, "ace_not_configured"

    headers = {"Authorization": f"Bearer {ACE_API_KEY}", "Content-Type": "application/json"}
    payload = {
        "addresses": [
            {"address": req.sender_address,   "chain": req.chain},
            {"address": req.receiver_address, "chain": req.chain},
        ]
    }

    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        try:
            resp = await client.post(f"{ACE_BASE_URL}/screen", headers=headers, json=payload)
            resp.raise_for_status()
        except httpx.TimeoutException:
            logger.error("Chainlink ACE timeout")
            return ComplianceStatus.PROVIDER_ERROR, "ace_timeout"
        except httpx.HTTPStatusError as e:
            logger.error("Chainlink ACE HTTP error: %s", e.response.status_code)
            return ComplianceStatus.PROVIDER_ERROR, f"ace_http_{e.response.status_code}"

    data = resp.json()

    for result in data.get("results", []):
        risk = result.get("riskLevel", "").upper()
        if result.get("isSanctioned"):
            return ComplianceStatus.SANCTIONED_ADDRESS, "ofac_sdn_match"
        if risk in ("HIGH", "SEVERE"):
            return ComplianceStatus.AML_BLOCKED, f"ace_risk_{risk.lower()}"

    return ComplianceStatus.APPROVED, "ace_clear"


# ── Client TRM Labs ───────────────────────────────────────────────────────────

async def _check_trm_labs(req: PaymentRequest) -> tuple[ComplianceStatus, str]:
    """
    Appelle TRM Labs /screening pour un screening étendu (190+ blockchains).
    Retourne (status, reason).
    Doc: https://docs.trmlabs.com/reference/screening
    """
    if not TRM_API_KEY:
        logger.warning("TRM_LABS_API_KEY not set — skipping TRM check")
        return ComplianceStatus.PROVIDER_ERROR, "trm_not_configured"

    headers = {"Authorization": f"Basic {TRM_API_KEY}", "Content-Type": "application/json"}
    payload = {
        "address": req.sender_address,
        "chain": req.chain,
        "accountExternalId": "redacted",   # Ne jamais envoyer d'identifiant client réel ici
    }

    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        try:
            resp = await client.post(f"{TRM_BASE_URL}/screening/addresses", headers=headers, json=payload)
            resp.raise_for_status()
        except httpx.TimeoutException:
            logger.error("TRM Labs timeout")
            return ComplianceStatus.PROVIDER_ERROR, "trm_timeout"
        except httpx.HTTPStatusError as e:
            logger.error("TRM Labs HTTP error: %s", e.response.status_code)
            return ComplianceStatus.PROVIDER_ERROR, f"trm_http_{e.response.status_code}"

    data = resp.json()
    entities = data.get("entities", [])

    for entity in entities:
        if entity.get("isSanctioned"):
            return ComplianceStatus.SANCTIONED_ADDRESS, "trm_sanctioned"
        risk = entity.get("riskScore", 0)
        if risk >= 70:
            return ComplianceStatus.AML_BLOCKED, f"trm_risk_score_{risk}"

    return ComplianceStatus.APPROVED, "trm_clear"


# ── Orchestrateur principal ───────────────────────────────────────────────────

async def _write_log(
    db: AsyncSession,
    req: PaymentRequest,
    status: ComplianceStatus,
    source: str,
    reason: str,
) -> None:
    log = ComplianceLog(
        sender_address=req.sender_address,
        receiver_address=req.receiver_address,
        chain=req.chain,
        amount_usdc=req.amount_usdc,
        status=status,
        decision_source=source,
        reason=reason,
        checked_at=datetime.now(timezone.utc),
    )
    db.add(log)
    await db.commit()


async def run_compliance_check(req: PaymentRequest, db: AsyncSession) -> None:
    """
    Exécute ACE puis TRM Labs en séquence.
    La première décision bloquante l'emporte.
    Lève HTTPException 403 si la transaction est rejetée.
    """
    checks = [
        (_check_chainlink_ace, "chainlink_ace"),
        (_check_trm_labs,      "trm_labs"),
    ]

    for check_fn, source in checks:
        status, reason = await check_fn(req)

        if status == ComplianceStatus.PROVIDER_ERROR:
            await _write_log(db, req, status, source, reason)
            if not FAIL_OPEN:
                raise HTTPException(
                    status_code=503,
                    detail={"code": "COMPLIANCE_PROVIDER_ERROR", "source": source},
                )
            # fail-open : on continue vers le prochain fournisseur
            continue

        await _write_log(db, req, status, source, reason)

        if status != ComplianceStatus.APPROVED:
            raise HTTPException(
                status_code=403,
                detail={"code": status.value, "source": source},
            )

    # Les deux fournisseurs ont approuvé


# ── Dépendance FastAPI ────────────────────────────────────────────────────────

def compliance_dependency(req: PaymentRequest):
    """
    Factory retournant une dépendance FastAPI injectable.
    Usage : dependencies=[Depends(compliance_dependency(payment_req))]
    """
    async def _dep(db: AsyncSession = Depends(get_db)) -> None:
        await run_compliance_check(req, db)
    return _dep
