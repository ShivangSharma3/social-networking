import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app import main
from app.dependencies import auth

key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
client = TestClient(main.app)


def headers(sub, **changes):
    now = int(time.time())
    claims = dict(
        iss=auth.settings.issuer,
        azp=auth.settings.origin,
        sub=sub,
        iat=now,
        nbf=now,
        exp=now + 120,
        sid="sess_test",
        fva=[1, 1],
    )
    claims.update(changes)
    return {"Authorization": "Bearer " + jwt.encode(claims, key, algorithm="RS256")}
