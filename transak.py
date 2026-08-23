"""
transak.py

Intégration Transak pour les ramps fiat ↔ crypto.
Docs : https://docs.transak.com/reference/

Variables d'environnement :
  TRANSAK_API_KEY  — clé API Transak
  TRANSAK_ENV      — "STAGING" (défaut) ou "PRODUCTION"
"""
import logging
import os
from typing import Optional
from urllib.parse import urlencode

import httpx

logger = logging.getLogger(__name__)

_ENV     = os.getenv("TRANSAK_ENV", "STAGING").upper()
_API_KEY = os.getenv("TRANSAK_API_KEY", "")

_BASE_URLS = {
    "STAGING":    "https://api-stg.transak.com",
    "PRODUCTION": "https://api.transak.com",
}
_WIDGET_URLS = {
    "STAGING":    "https://global-stg.transak.com",
    "PRODUCTION": "https://global.transak.com",
}

BASE_URL   = _BASE_URLS.get(_ENV, _BASE_URLS["STAGING"])
WIDGET_URL = _WIDGET_URLS.get(_ENV, _WIDGET_URLS["STAGING"])
TIMEOUT_S  = float(os.getenv("TRANSAK_TIMEOUT_S", "10"))

# Frais Transak par défaut si l'API ne répond pas (fallback)
DEFAULT_TRANSAK_FEE_PCT = 0.0149  # 1.49 %


class TransakManager:
    """
    Client pour l'API Transak v2.
    Gère les devises fiat supportées, les prix et la génération de widgets.
    """

    def __init__(self):
        self._headers = {
            "api-key": _API_KEY,
            "Content-Type": "application/json",
        }

    async def get_supported_fiat_currencies(self) -> list[dict]:
        """
        GET /api/v2/currencies/fiat-currencies
        Retourne la liste des devises fiat supportées (50+ devises).
        """
        url = f"{BASE_URL}/api/v2/currencies/fiat-currencies"
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            try:
                resp = await client.get(url, headers=self._headers)
                resp.raise_for_status()
                data = resp.json()
                return data.get("response", [])
            except httpx.TimeoutException:
                logger.error("Transak timeout on fiat-currencies")
                raise
            except httpx.HTTPStatusError as e:
                logger.error("Transak HTTP error %s on fiat-currencies", e.response.status_code)
                raise

    async def get_price_quote(
        self,
        fiat: str,
        crypto: str,
        amount: float,
        network: str,
        is_buy: bool = True,
    ) -> dict:
        """
        GET /api/v2/currencies/price
        Retourne le prix et les frais d'une conversion fiat→crypto (ou crypto→fiat).

        Paramètres :
          fiat    — code devise fiat (ex: "EUR", "USD")
          crypto  — code crypto (ex: "USDC", "ETH")
          amount  — montant en devise fiat
          network — réseau blockchain (ex: "ethereum", "base")
          is_buy  — True = fiat→crypto, False = crypto→fiat
        """
        params = {
            "fiatCurrency":   fiat.upper(),
            "cryptoCurrency": crypto.upper(),
            "fiatAmount":     amount,
            "network":        network,
            "isBuyOrSell":    "BUY" if is_buy else "SELL",
            "partnerApiKey":  _API_KEY,
        }
        url = f"{BASE_URL}/api/v2/currencies/price"
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            try:
                resp = await client.get(url, params=params, headers=self._headers)
                resp.raise_for_status()
                data = resp.json().get("response", {})
                return {
                    "fiat":             fiat.upper(),
                    "crypto":           crypto.upper(),
                    "fiat_amount":      data.get("fiatAmount", amount),
                    "crypto_amount":    data.get("cryptoAmount"),
                    "network_fee":      data.get("networkFee", 0),
                    "transak_fee":      data.get("totalFee", 0),
                    "transak_fee_pct":  data.get("feeDecimal", DEFAULT_TRANSAK_FEE_PCT),
                    "conversion_price": data.get("conversionPrice"),
                    "network":          network,
                }
            except httpx.TimeoutException:
                logger.error("Transak timeout on price quote")
                raise
            except httpx.HTTPStatusError as e:
                logger.error("Transak HTTP error %s on price quote", e.response.status_code)
                raise

    def generate_widget_url(
        self,
        wallet_address: str,
        fiat: str,
        crypto: str,
        amount: float,
        network: str = "ethereum",
        disable_payment_methods: str = "",
    ) -> str:
        """
        Construit l'URL du widget Transak pour initier un achat fiat→crypto.
        L'URL peut être intégrée dans un iframe ou ouverte dans un navigateur.
        """
        params = {
            "apiKey":           _API_KEY,
            "walletAddress":    wallet_address,
            "fiatCurrency":     fiat.upper(),
            "cryptoCurrencyCode": crypto.upper(),
            "fiatAmount":       amount,
            "network":          network,
            "isBuyOrSell":      "BUY",
            "hideMenu":         "true",
            "themeColor":       "0052FF",
        }
        if disable_payment_methods:
            params["disablePaymentMethods"] = disable_payment_methods

        return f"{WIDGET_URL}?{urlencode(params)}"

    async def get_supported_countries(self) -> list[dict]:
        """
        GET /api/v2/countries
        Retourne la liste des pays supportés avec les méthodes de paiement disponibles.
        """
        url = f"{BASE_URL}/api/v2/countries"
        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            try:
                resp = await client.get(url, headers=self._headers)
                resp.raise_for_status()
                return resp.json().get("response", [])
            except httpx.HTTPStatusError as e:
                logger.error("Transak HTTP error %s on countries", e.response.status_code)
                raise

    async def get_supported_crypto_currencies(self, network: Optional[str] = None) -> list[dict]:
        """
        GET /api/v2/currencies/crypto-currencies
        Retourne les cryptos supportées, filtrées par réseau si précisé.
        """
        url = f"{BASE_URL}/api/v2/currencies/crypto-currencies"
        params = {"partnerApiKey": _API_KEY}
        if network:
            params["network"] = network

        async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
            try:
                resp = await client.get(url, params=params, headers=self._headers)
                resp.raise_for_status()
                return resp.json().get("response", [])
            except httpx.HTTPStatusError as e:
                logger.error("Transak HTTP error %s on crypto-currencies", e.response.status_code)
                raise
