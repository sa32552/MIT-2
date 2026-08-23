# Payment Routes API

Plateforme de paiements transfrontaliers B2B qui route des stablecoins (USDC) entre blockchains via des smart contracts.

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    FastAPI (main.py)                         │
│                                                             │
│  /route (x402)          /execute (API key)                  │
│       │                       │                             │
│  x402/verifier ──────▶  compliance.py                       │
│  x402/settler           (Chainlink ACE + TRM Labs)          │
│       │                       │                             │
│            routing.py (BFS + coût total)                    │
│                 │                    │                      │
│         exchanges.py           transak.py                   │
│         (ccxt — 100+)          (170+ pays)                  │
│                                                             │
│  Smart contracts (Base Sepolia)                             │
│  Escrow.sol ← oracle signé ← lambda_agent.py               │
└─────────────────────────────────────────────────────────────┘
```

## Stack

| Couche | Technologie |
|---|---|
| API | FastAPI + Uvicorn |
| Routage | BFS + ccxt (100+ exchanges) |
| Ramps fiat | Transak (50+ devises, 170+ pays) |
| Conformité | Chainlink ACE + TRM Labs |
| Paiement agents IA | Protocole x402 (EIP-3009) |
| Smart contracts | Solidity 0.8.25 + OpenZeppelin |
| Tests Solidity | Hardhat |
| Base de données | PostgreSQL + SQLAlchemy async |
| Migrations | Alembic |

## Installation

```bash
git clone https://github.com/sa32552/MIT-2
cd MIT-2
pip install -r requirements.txt
cp .env.example .env   # remplir les clés API
```

## Lancement

```bash
uvicorn main:app --reload
```

Documentation Swagger : http://localhost:8000/docs

## Endpoints

| Méthode | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | — | Statut de l'API |
| `POST` | `/route` | x402 (USDC) | Route optimale pour agents IA |
| `POST` | `/execute` | X-API-Key | Exécution paiement B2B |
| `GET` | `/network/coverage` | X-API-Key | Couverture mondiale |

## Flux x402 (agents IA)

```
1. POST /route  →  402 + X-Payment-Requirements
2. Agent signe EIP-3009 (TransferWithAuthorization)
3. POST /route  →  X-Payment: <base64>
4. Vérification signature + settlement on-chain
5. 200 + route optimale avec frais détaillés
```

## Réponse /route

```json
{
  "amount": 1.0,
  "currency_from": "BTC",
  "currency_to": "USDT",
  "network": "base-sepolia",
  "path": ["BTC", "USDT"],
  "converted_amount": 66933.0,
  "exchanges": [{"exchange": "binance", "fee": 0.001, "net_rate": 66933.0}],
  "transak": null,
  "fees": {
    "exchange_fee_pct": 0.001,
    "exchange_fee_usd": 66.93,
    "transak_fee_usd": 0.0,
    "gas_fee_usd": 0.05,
    "total_fee_usd": 66.98
  }
}
```

## Smart contracts

```bash
cd contracts
npm install
npx hardhat test          # 20 tests
npx hardhat run deploy.js --network base-sepolia
```

### Escrow.sol

- `lock(amount)` — verrouille USDC, retourne un `lockId`
- `release(lockId, recipient, signature)` — libère sur signature oracle ECDSA
- `refund(lockId)` — remboursement par le déposant

## Tests Python

```bash
python -m pytest test/ -v   # 36 tests
```

| Fichier | Tests | Couverture |
|---|---|---|
| `test_route.py` | 7 | /health, /route, /execute |
| `test_x402.py` | 11 | Flux 402, EIP-712, settlement |
| `test_network.py` | 18 | Exchanges, Transak, frais |

## Variables d'environnement

Voir `.env.example` pour la liste complète.

| Variable | Description |
|---|---|
| `API_KEYS` | Clés API B2B (séparées par virgule) |
| `DATABASE_URL` | PostgreSQL async |
| `CHAINLINK_ACE_API_KEY` | Conformité on-chain |
| `TRM_LABS_API_KEY` | Screening AML |
| `TRANSAK_API_KEY` | Ramps fiat/crypto |
| `TRANSAK_ENV` | `STAGING` ou `PRODUCTION` |
| `CCXT_SANDBOX` | `true` pour le mode test |
| `X402_PAYMENT_RECIPIENT` | Adresse de réception USDC |
| `X402_NETWORK` | Réseau (ex: `base-sepolia`) |

## Migrations base de données

```bash
alembic upgrade head
```

## Couverture mondiale

- 100+ exchanges via CCXT
- 50+ devises fiat via Transak
- 170+ pays couverts
- 190+ blockchains screenées (TRM Labs)
