"""OIDC bearer-token verification, stdlib only (RS256 against a JWKS).

The board's SSO seam: your identity provider issues the tokens, this
module checks them — signature against the provider's published keys,
issuer, audience, expiry — with nothing but `urllib` + raw RSA
(`pow(sig, e, n)` compared against the PKCS#1 v1.5 block). No JWT
library, no crypto dependency; RS256 against a JWKS is small enough to
verify honestly in stdlib, and anything fancier (client-secret flows,
redirect dances) stays in front of the board, where it belongs:

    board = BoardServer(board, oidc={
        "issuer": "https://login.example.com",
        "audience": "circuitflow-board",
        # "jwks_url": "https://login.example.com/.well-known/jwks.json",  # derived
        # "role_claim": "role",   # default
    })

Every failure — malformed token, unknown kid, bad signature, wrong
issuer/audience, expired — is simply "not authenticated" (None), never
an exception leaking into a request handler. Signing keys are fetched
lazily and cached per kid; an unknown kid triggers one refetch (key
rotation), then fails.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.request
from typing import Any, Callable, Dict, Optional

from .debuglog import get_logger

_log = get_logger("oidc")

_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def fetch_jwks(url: str) -> Dict[str, Any]:
    """GET a JWKS document. Raises OSError/ValueError on any failure —
    callers in request paths catch and treat as unauthenticated."""
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _b64url_decode(segment: str) -> bytes:
    segment = segment.strip()
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _int_from_b64url(segment: str) -> int:
    return int.from_bytes(_b64url_decode(segment), "big")


def _verify_rs256(signing_input: bytes, signature: bytes, n: int, e: int) -> bool:
    if n <= 0 or e <= 0 or not signature:
        return False
    k = (n.bit_length() + 7) // 8
    if len(signature) > k:
        return False
    m = pow(int.from_bytes(signature, "big"), e, n)
    em = m.to_bytes(k, "big")
    digest = hashlib.sha256(signing_input).digest()
    tail = _SHA256_DIGEST_INFO + digest
    if k < len(tail) + 11:
        return False
    expected = b"\x00\x01" + b"\xff" * (k - len(tail) - 3) + b"\x00" + tail
    return hmac.compare_digest(em, expected)


def _find_key(jwks: Dict[str, Any], kid: Optional[str]) -> Optional[Dict[str, Any]]:
    keys = [k for k in (jwks.get("keys") or []) if isinstance(k, dict)]
    if kid:
        for key in keys:
            if key.get("kid") == kid:
                return key
        return None
    return keys[0] if len(keys) == 1 else None


def verify_token(token: str, *, issuer: Optional[str] = None,
                 audience: Optional[str] = None,
                 jwks: Optional[Dict[str, Any]] = None,
                 jwks_url: Optional[str] = None,
                 fetch: Callable[[str], Dict[str, Any]] = fetch_jwks,
                 now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Verified claims dict, or None for any failure whatsoever."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, signature_b64 = parts
        header = json.loads(_b64url_decode(header_b64))
        if header.get("alg") != "RS256":
            return None
        document = jwks
        if document is None:
            if not jwks_url:
                return None
            document = fetch(jwks_url)
        key = _find_key(document, header.get("kid"))
        if key is None or key.get("kty", "RSA") != "RSA":
            return None
        n = _int_from_b64url(str(key["n"]))
        e = _int_from_b64url(str(key["e"]))
        signature = _b64url_decode(signature_b64)
        signing_input = ("%s.%s" % (header_b64, payload_b64)).encode("ascii")
        if not _verify_rs256(signing_input, signature, n, e):
            return None
        claims = json.loads(_b64url_decode(payload_b64))
        if not isinstance(claims, dict):
            return None
        if issuer is not None and claims.get("iss") != issuer:
            return None
        if audience is not None:
            aud = claims.get("aud")
            audiences = aud if isinstance(aud, list) else [aud]
            if audience not in audiences:
                return None
        exp = claims.get("exp")
        if exp is not None and float(exp) <= (now if now is not None else time.time()):
            return None
        return claims
    except Exception as exc:  # every failure mode is just "not authenticated"
        _log.debug("oidc token rejected: %s", exc)
        return None


def role_from_claims(claims: Dict[str, Any], role_claim: str = "role") -> str:
    """Board role from a verified token: valid token, no recognized role
    claim → viewer (least privilege)."""
    value = claims.get(role_claim)
    values = value if isinstance(value, list) else [value]
    for item in values:
        text = str(item or "").strip().lower()
        if text in ("operator", "admin", "board-operator"):
            return "operator"
        if text in ("viewer", "reader", "readonly", "read-only", "board-viewer"):
            return "viewer"
    return "viewer"


__all__ = ["fetch_jwks", "verify_token", "role_from_claims"]
