"""Signed Kalshi Trade API v2 client.

Credentials come from the environment, then from files next to this module.
Nothing secret is stored in this file.

  KALSHI_API_KEY_ID          falls back to api_key_id.txt
  KALSHI_PRIVATE_KEY_PATH    PEM file path
  KALSHI_PRIVATE_KEY_PEM     PEM text, used when no path is set
                             falls back to coach.txt in this folder
  KALSHI_BASE_URL            optional override; default is the live host
"""

import os
import time
import base64
import uuid
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlparse
from typing import Optional, Dict, Any

import requests
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.backends import default_backend


_DIR = Path(__file__).resolve().parent

DEFAULT_BASE_URL = "https://external-api.kalshi.com/trade-api/v2"

_SIDES = ("bid", "ask")
_TIF = ("fill_or_kill", "good_till_canceled", "immediate_or_cancel")
_STP = ("taker_at_cross", "maker")


class KalshiError(RuntimeError):
    """Kalshi returned a non-success status, or the request never completed."""


class KalshiClient:
    def __init__(
        self,
        api_key_id: Optional[str] = None,
        private_key_path: Optional[str] = None,
        private_key_pem: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: int = 15,
    ):
        self.api_key_id = (api_key_id or "").strip()
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        if "demo" in urlparse(self.base_url).netloc.lower():
            raise ValueError(
                "Demo host is disabled. Unset KALSHI_BASE_URL and use the live API."
            )

        if not self.api_key_id:
            raise ValueError(
                "Missing API key ID. Set KALSHI_API_KEY_ID or fill api_key_id.txt."
            )

        pem_bytes = _pem_bytes(private_key_path, private_key_pem)
        try:
            self.private_key = serialization.load_pem_private_key(
                pem_bytes, password=None, backend=default_backend()
            )
        except Exception as e:
            raise ValueError(f"Failed to load Kalshi private key: {e}") from e

    def get_balance(self) -> Dict[str, Any]:
        return self._request("GET", "/portfolio/balance")

    def get_positions(self, **params: Any) -> Dict[str, Any]:
        return self._request("GET", "/portfolio/positions", params=params or None)

    def get_orders(self, status: Optional[str] = None, **params: Any) -> Dict[str, Any]:
        query = dict(params)
        if status:
            query["status"] = status
        return self._request("GET", "/portfolio/orders", params=query or None)

    def get_markets(
        self,
        status: Optional[str] = None,
        series_ticker: Optional[str] = None,
        limit: int = 200,
        cursor: Optional[str] = None,
        **params: Any,
    ) -> Dict[str, Any]:
        query: Dict[str, Any] = dict(params)
        if status:
            query["status"] = status
        if series_ticker:
            query["series_ticker"] = series_ticker
        if limit:
            query["limit"] = limit
        if cursor:
            query["cursor"] = cursor
        return self._request("GET", "/markets", params=query or None)

    def place_order(
        self,
        ticker: str,
        side: str,
        count,
        price,
        time_in_force: str = "good_till_canceled",
        self_trade_prevention_type: str = "taker_at_cross",
        client_order_id: Optional[str] = None,
        **extra: Any,
    ) -> Dict[str, Any]:
        """POST /portfolio/events/orders. Count and price go out as fixed-point strings."""
        if side not in _SIDES:
            raise ValueError(f"side {side!r} must be one of {_SIDES}")
        if time_in_force not in _TIF:
            raise ValueError(f"time_in_force {time_in_force!r} must be one of {_TIF}")
        if self_trade_prevention_type not in _STP:
            raise ValueError(
                f"self_trade_prevention_type {self_trade_prevention_type!r} must be one of {_STP}"
            )

        body = {
            "ticker": ticker,
            "client_order_id": client_order_id or str(uuid.uuid4()),
            "side": side,
            "count": _count_string(count),
            "price": _price_string(price),
            "time_in_force": time_in_force,
            "self_trade_prevention_type": self_trade_prevention_type,
        }
        body.update(extra)
        return self._request("POST", "/portfolio/events/orders", json_body=body)

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        # Sign the path from the API root, with no query string.
        sign_path = urlparse(self.base_url + path).path.split("?")[0]
        timestamp = str(int(time.time() * 1000))
        signature = _sign(self.private_key, timestamp, method.upper(), sign_path)
        headers = {
            "KALSHI-ACCESS-KEY": self.api_key_id,
            "KALSHI-ACCESS-SIGNATURE": signature,
            "KALSHI-ACCESS-TIMESTAMP": timestamp,
            "Accept": "application/json",
        }
        if json_body is not None:
            headers["Content-Type"] = "application/json"

        try:
            response = requests.request(
                method.upper(),
                self.base_url + path,
                params=params,
                json=json_body,
                headers=headers,
                timeout=self.timeout,
            )
        except requests.RequestException as e:
            raise KalshiError(f"{method} {path} failed: {e}") from e

        if response.status_code >= 400:
            detail = response.text.strip() or response.reason
            hint = _auth_hint(response.status_code, detail, self.base_url)
            message = f"{method} {path} -> {response.status_code}: {detail}"
            if hint:
                message = f"{message}\n{hint}"
            raise KalshiError(message)

        if not response.content:
            return {}
        return response.json()


def from_env() -> "KalshiClient":
    """Build a client from the environment, then from files in this folder."""
    key_id = os.environ.get("KALSHI_API_KEY_ID", "").strip()
    if not key_id:
        key_file = _DIR / "api_key_id.txt"
        if key_file.is_file():
            key_id = _key_id_from_text(key_file.read_text(encoding="utf-8"))

    key_path = os.environ.get("KALSHI_PRIVATE_KEY_PATH", "").strip() or None
    key_pem = os.environ.get("KALSHI_PRIVATE_KEY_PEM", "").strip() or None
    if not key_path and not key_pem:
        local_key = _DIR / "coach.txt"
        if local_key.is_file():
            key_path = str(local_key)

    base_url = os.environ.get("KALSHI_BASE_URL", "").strip() or None
    return KalshiClient(
        api_key_id=key_id,
        private_key_path=key_path,
        private_key_pem=key_pem,
        base_url=base_url,
    )


def _pem_bytes(private_key_path: Optional[str], private_key_pem: Optional[str]) -> bytes:
    if private_key_pem and private_key_pem.strip():
        return private_key_pem.strip().encode("utf-8")
    if private_key_path:
        path = Path(private_key_path).expanduser()
        if not path.is_file():
            raise ValueError(f"Private key file not found: {path}")
        return path.read_bytes()
    raise ValueError(
        "Missing private key. Set KALSHI_PRIVATE_KEY_PATH, "
        "or keep the PEM in coach.txt next to this module."
    )


def _key_id_from_text(text: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if line.count("-") >= 4 and len(line) >= 32:
            return line
    raise ValueError("api_key_id.txt has no API key ID (expected a UUID).")


def _auth_hint(status: int, detail: str, base_url: str) -> str:
    if status != 401 or "NOT_FOUND" not in detail:
        return ""
    return f"No API key with this ID on {base_url}."


def _sign(private_key, timestamp: str, method: str, path: str) -> str:
    message = f"{timestamp}{method}{path}".encode("utf-8")
    if isinstance(private_key, Ed25519PrivateKey):
        signature = private_key.sign(message)
    else:
        signature = private_key.sign(
            message,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.DIGEST_LENGTH,
            ),
            hashes.SHA256(),
        )
    return base64.b64encode(signature).decode("utf-8")


def _count_string(count) -> str:
    value = Decimal(str(count)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if value <= 0:
        raise ValueError(f"count {count} must be positive")
    return f"{value:.2f}"


def _price_string(price) -> str:
    value = Decimal(str(price)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    if not (Decimal("0.01") <= value <= Decimal("0.99")):
        raise ValueError(f"price {price} outside [0.01, 0.99]")
    return f"{value:.4f}"
