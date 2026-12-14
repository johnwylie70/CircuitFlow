"""OIDC board auth: RS256 verification + header login with roles."""

from __future__ import annotations

import base64
import hashlib
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

from circuitflow.oidc import role_from_claims, verify_token


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _is_prime(n: int) -> bool:
    if n < 2:
        return False
    small = [2, 3, 5, 7, 11, 13, 17, 19, 23, 29]
    for p in small:
        if n % p == 0:
            return n == p
    d = n - 1
    r = 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for a in (2, 7, 61):
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _keypair(seed=7):
    rng = random.Random(seed)

    def prime():
        while True:
            candidate = rng.getrandbits(512) | (1 << 511) | 1
            if _is_prime(candidate):
                return candidate

    p, q = prime(), prime()
    n = p * q
    e = 65537
    d = pow(e, -1, (p - 1) * (q - 1))
    return n, e, d


N, E, D = _keypair()
JWKS = {"keys": [{"kid": "test-1", "kty": "RSA",
                 "n": _b64u(N.to_bytes((N.bit_length() + 7) // 8, "big")),
                 "e": _b64u(E.to_bytes(3, "big"))}]}

_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _sign(claims, kid="test-1"):
    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    head = _b64u(json.dumps(header).encode())
    body = _b64u(json.dumps(claims).encode())
    msg = ("%s.%s" % (head, body)).encode()
    tail = _DIGEST_INFO + hashlib.sha256(msg).digest()
    k = (N.bit_length() + 7) // 8
    em = b"\x00\x01" + b"\xff" * (k - len(tail) - 3) + b"\x00" + tail
    sig = pow(int.from_bytes(em, "big"), D, N).to_bytes(k, "big")
    return "%s.%s" % (msg.decode(), _b64u(sig))


def _claims(**over):
    claims = {
        "iss": "https://login.example.com",
        "aud": "circuitflow-board",
        "exp": int(time.time()) + 3600,
        "sub": "alice",
        "role": "operator",
    }
    claims.update(over)
    return claims


def test_verify_token_happy_and_failures():
    token = _sign(_claims())
    got = verify_token(token, issuer="https://login.example.com",
                       audience="circuitflow-board", jwks=JWKS)
    assert got["sub"] == "alice"
    assert verify_token(_sign(_claims(iss="https://evil.example")),
                        issuer="https://login.example.com",
                        audience="circuitflow-board", jwks=JWKS) is None
    assert verify_token(_sign(_claims(aud="other-app")),
                        issuer="https://login.example.com",
                        audience="circuitflow-board", jwks=JWKS) is None
    assert verify_token(_sign(_claims(exp=int(time.time()) - 10)),
                        issuer="https://login.example.com",
                        audience="circuitflow-board", jwks=JWKS) is None
    tampered = token[:-3] + ("AAA" if not token.endswith("AAA") else "BBB")
    assert verify_token(tampered, jwks=JWKS) is None
    assert verify_token("not-a-jwt", jwks=JWKS) is None


def test_role_from_claims_least_privilege():
    assert role_from_claims({"role": "operator"}) == "operator"
    assert role_from_claims({"role": ["viewer", "operator"]}) == "viewer"
    assert role_from_claims({"groups": ["board-operator"]}, "groups") == "operator"
    assert role_from_claims({"sub": "x"}) == "viewer"


def test_board_oidc_header_auth_and_roles(monkeypatch):
    from circuitflow.board import MemoryBoard
    from circuitflow.board_server import BoardServer

    monkeypatch.setattr("circuitflow.oidc.fetch_jwks", lambda url: JWKS)
    board = MemoryBoard([{"id": "T1", "title": "t", "status": "Ready", "kind": "ticket"}])
    server = BoardServer(board, oidc={
        "issuer": "https://login.example.com",
        "audience": "circuitflow-board",
        "jwks_url": "https://login.example.com/jwks.json",
    })
    url = server.start("127.0.0.1", 0)
    try:
        def call(path, token=None, data=None):
            headers = {}
            if token:
                headers["Authorization"] = "Bearer " + token
            req = urllib.request.Request(url + path, headers=headers,
                                         data=data, method="POST" if data else "GET")
            try:
                with urllib.request.urlopen(req, timeout=5) as response:
                    return response.status, response.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as exc:
                return exc.code, exc.read().decode("utf-8", "replace")

        # No token: redirected to the login page (open board is over).
        status, body = call("/")
        assert "Log in" in body or "Password" in body

        operator = _sign(_claims())
        status, _ = call("/", token=operator)
        assert status == 200
        prefs = urllib.parse.urlencode({"collapsed": "Specs"}).encode()
        status, _ = call("/api/prefs", token=operator, data=prefs)
        assert status == 200

        viewer = _sign(_claims(role="viewer", sub="bob"))
        status, _ = call("/api/prefs", token=viewer, data=prefs)
        assert status == 403

        expired = _sign(_claims(exp=int(time.time()) - 60))
        status, body = call("/", token=expired)
        assert "Log in" in body or "Password" in body
    finally:
        server.stop()
