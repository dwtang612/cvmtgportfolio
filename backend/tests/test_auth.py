"""Supabase access-token checks: every claim rule, key handling, and the known attacks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from uuid import UUID

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.auth import (
    INVALID_TOKEN,
    KEYS_UNAVAILABLE,
    NOT_CONFIGURED,
    AuthError,
    SigningKeys,
    verify_token,
)
from tests.fake_supabase import ISSUER, SUPABASE_URL, USER_ID, FakeSupabase


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def supa() -> FakeSupabase:
    return FakeSupabase()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def keys(supa, clock) -> SigningKeys:
    return SigningKeys(f"{ISSUER}/.well-known/jwks.json", supa.fetch, clock)


def verify(token: str, keys: SigningKeys):
    return verify_token(token, SUPABASE_URL, keys)


def rejected(token: str, keys: SigningKeys) -> AuthError:
    with pytest.raises(AuthError) as info:
        verify(token, keys)
    return info.value


def test_a_valid_token_gives_the_user_from_its_sub_claim(supa, keys):
    user = verify(supa.token(), keys)
    assert user.id == UUID(USER_ID)
    assert user.email == "player@example.com"
    assert user.session_id == "00000000-0000-0000-0000-000000000007"


def test_rsa_keys_work_too(supa, keys):
    supa.published.append(supa.jwk(supa.rsa_key, "rsa1", "RS256"))
    assert verify(supa.token(key=supa.rsa_key, kid="rsa1", alg="RS256"), keys).id == UUID(USER_ID)


def test_email_is_optional(supa, keys):
    assert verify(supa.token(email=None), keys).email is None


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": int(time.time()) - 120},  # expired, beyond the 30 s leeway
        {"iat": None},
        {"exp": None},
        {"iss": "https://otherproject.supabase.co/auth/v1"},  # another project's token
        {"iss": "supabase"},  # anon / service_role keys use this issuer
        {"aud": "anon"},
        {"aud": None},
        {"role": "service_role"},
        {"role": "anon"},
        {"is_anonymous": True},
        {"sub": "not-a-uuid"},
        {"sub": None},
    ],
)
def test_claim_rules(supa, keys, claims):
    assert rejected(supa.token(**claims), keys) is INVALID_TOKEN


def test_small_clock_skew_is_tolerated(supa, keys):
    assert verify(supa.token(exp=int(time.time()) - 10), keys)


def test_a_token_signed_by_another_key_with_a_known_kid_is_rejected(supa, keys):
    impostor = ec.generate_private_key(ec.SECP256R1())
    assert rejected(supa.token(key=impostor), keys) is INVALID_TOKEN


def test_a_tampered_payload_is_rejected(supa, keys):
    head, body, sig = supa.token().split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=="))
    claims["sub"] = "00000000-0000-4000-8000-000000000001"  # someone else's account
    forged = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    assert rejected(f"{head}.{forged}.{sig}", keys) is INVALID_TOKEN


def test_alg_none_is_rejected(supa, keys):
    token = jwt.encode(supa.claims(), None, algorithm="none", headers={"kid": "ec1"})
    assert rejected(token, keys) is INVALID_TOKEN


def test_hs256_signed_with_the_public_key_is_rejected(supa, keys):
    """Key confusion: an attacker uses the published public key as an HMAC secret."""
    pem = supa.ec_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","kid":"ec1","typ":"JWT"}').rstrip(b"=")
    body = base64.urlsafe_b64encode(json.dumps(supa.claims()).encode()).rstrip(b"=")
    signing_input = header + b"." + body
    sig = base64.urlsafe_b64encode(hmac.new(pem, signing_input, hashlib.sha256).digest())
    token = (signing_input + b"." + sig.rstrip(b"=")).decode()
    assert rejected(token, keys) is INVALID_TOKEN


def test_a_header_algorithm_that_does_not_match_the_key_is_rejected(supa, keys):
    supa.published.append(supa.jwk(supa.rsa_key, "rsa1", "RS256"))
    # RS256 signature, but naming the EC key's kid
    assert rejected(supa.token(key=supa.rsa_key, kid="ec1", alg="RS256"), keys) is INVALID_TOKEN


def test_a_legacy_symmetric_key_in_the_jwks_is_never_used(supa, keys):
    secret = "legacy-shared-secret-of-at-least-32-bytes!"
    supa.published.append(
        {
            "kty": "oct",
            "kid": "legacy",
            "alg": "HS256",
            "k": base64.urlsafe_b64encode(secret.encode()).decode(),
        }
    )
    token = jwt.encode(supa.claims(), secret, algorithm="HS256", headers={"kid": "legacy"})
    assert rejected(token, keys) is INVALID_TOKEN


@pytest.mark.parametrize("token", ["", "garbage", "a.b.c", "x" * 9000])
def test_malformed_tokens(keys, token):
    assert rejected(token, keys) is INVALID_TOKEN


def test_token_without_kid_is_rejected(supa, keys):
    token = jwt.encode(supa.claims(), supa.ec_key, algorithm="ES256")
    assert rejected(token, keys) is INVALID_TOKEN


def test_not_configured_is_503_without_fetching(supa, keys):
    with pytest.raises(AuthError) as info:
        verify_token(supa.token(), None, keys)
    assert info.value is NOT_CONFIGURED
    assert supa.fetches == 0


# --- key fetching and caching --------------------------------------------------------------


def test_keys_are_cached_for_ten_minutes(supa, keys, clock):
    for _ in range(5):
        verify(supa.token(), keys)
    assert supa.fetches == 1
    clock.now += 601
    verify(supa.token(), keys)
    assert supa.fetches == 2


def test_a_rotated_key_is_picked_up_on_first_use(supa, keys, clock):
    verify(supa.token(), keys)
    new_key = ec.generate_private_key(ec.SECP256R1())
    supa.published.append(supa.jwk(new_key, "ec2", "ES256"))
    clock.now += 31
    assert verify(supa.token(key=new_key, kid="ec2"), keys)
    assert supa.fetches == 2


def test_unknown_kids_cannot_make_us_hammer_supabase(supa, keys, clock):
    verify(supa.token(), keys)
    for n in range(20):
        rejected(supa.token(kid=f"made-up-{n}"), keys)
    assert supa.fetches == 1  # within 30 s of the last fetch: no refetch
    clock.now += 31
    rejected(supa.token(kid="made-up-again"), keys)
    assert supa.fetches == 2


def test_supabase_down_with_no_keys_is_503(supa, keys):
    supa.down = True
    assert rejected(supa.token(), keys) is KEYS_UNAVAILABLE


def test_supabase_down_after_a_fetch_keeps_the_old_keys(supa, keys, clock):
    verify(supa.token(), keys)
    supa.down = True
    clock.now += 601
    assert verify(supa.token(), keys).id == UUID(USER_ID)
