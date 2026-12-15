"""A stand-in Supabase project for sign-in tests: its own keys, tokens, and a JWKS endpoint."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

SUPABASE_URL = "https://testprojectref.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"
USER_ID = "8f14e45f-ceea-467a-9575-5b4a3e6b1c11"


class FakeSupabase:
    def __init__(self) -> None:
        self.ec_key = ec.generate_private_key(ec.SECP256R1())
        self.rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.published = [self.jwk(self.ec_key, "ec1", "ES256")]
        self.fetches = 0
        self.down = False

    @staticmethod
    def jwk(private_key: Any, kid: str, alg: str) -> dict[str, Any]:
        algorithm = ECAlgorithm if alg == "ES256" else RSAAlgorithm
        entry = json.loads(algorithm.to_jwk(private_key.public_key()))
        return {**entry, "kid": kid, "alg": alg, "use": "sig"}

    def fetch(self, url: str) -> dict[str, Any]:
        assert url == f"{ISSUER}/.well-known/jwks.json"
        self.fetches += 1
        if self.down:
            raise ConnectionError("unreachable")
        return {"keys": list(self.published)}

    def claims(self, **overrides: Any) -> dict[str, Any]:
        now = int(time.time())
        base = {
            "iss": ISSUER,
            "aud": "authenticated",
            "role": "authenticated",
            "sub": USER_ID,
            "email": "player@example.com",
            "session_id": str(uuid.UUID(int=7)),
            "is_anonymous": False,
            "aal": "aal1",
            "iat": now,
            "exp": now + 3600,
        }
        base.update(overrides)
        return {k: v for k, v in base.items() if v is not None}

    def token(self, *, key: Any = None, kid: str = "ec1", alg: str = "ES256", **claims: Any) -> str:
        return jwt.encode(
            self.claims(**claims), key or self.ec_key, algorithm=alg, headers={"kid": kid}
        )
