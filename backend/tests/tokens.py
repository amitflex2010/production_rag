"""Locally signed tokens, so API tests need no identity provider."""

import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = "https://issuer.example.invalid/realms/helpdesk"
AUDIENCE = "helpdesk-api"
TENANT = "11111111-1111-4111-8111-111111111111"
OTHER_TENANT = "22222222-2222-4222-8222-222222222222"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ATTACKER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class StaticKeys:
    def get(self, kid: str) -> Any:
        return KEY.public_key() if kid == "test-key" else None


def claims(**changes: Any) -> dict[str, Any]:
    now = int(time.time())
    values: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "user-1",
        "iat": now,
        "exp": now + 300,
        "tenant_id": TENANT,
        "departments": ["HR"],
        "roles": ["employee", "offline_access"],
    }
    values.update(changes)
    return {name: value for name, value in values.items() if value is not None}


def token(key: Any = KEY, algorithm: str = "RS256", kid: str = "test-key", **changes: Any) -> str:
    return jwt.encode(claims(**changes), key, algorithm=algorithm, headers={"kid": kid})
