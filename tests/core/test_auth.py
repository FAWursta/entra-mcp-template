"""Which tokens the server accepts."""

import time

import anyio
import jwt
import pytest
from conftest import CLIENT_APP, SERVER_APP, TENANT, FakeEntra
from cryptography.hazmat.primitives.asymmetric import rsa

from entra_mcp.core.auth import EntraTokenVerifier
from entra_mcp.core.config import EntraSettings

FULL_SCOPE = f"api://{SERVER_APP}/mcp.access"


def verify(settings: EntraSettings, entra: FakeEntra, token: str):
    return anyio.run(EntraTokenVerifier(settings, jwks_uri=entra.jwks_uri).verify_token, token)


def test_accepts_a_valid_user_token(settings, fake_entra):
    result = verify(settings, fake_entra, fake_entra.user_token())
    assert result.client_id == CLIENT_APP
    assert result.scopes == [FULL_SCOPE]


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"aud": "00000003-0000-0000-c000-000000000000"}, id="token for Graph"),
        pytest.param({"aud": f"api://{SERVER_APP}"}, id="v1 audience"),
        pytest.param({"iss": f"https://sts.windows.net/{TENANT}/"}, id="v1 issuer"),
        pytest.param({"tid": "another-tenant"}, id="another tenant"),
        pytest.param({"exp": int(time.time()) - 3600}, id="expired"),
        pytest.param({"nbf": int(time.time()) + 3600}, id="not valid yet"),
        pytest.param({"azp": None}, id="no client app"),
        pytest.param({"exp": None}, id="never expires"),
    ],
)
def test_rejects_wrong_claims(settings, fake_entra, changes):
    assert verify(settings, fake_entra, fake_entra.user_token(**changes)) is None


def test_rejects_forged_signatures(settings, fake_entra):
    attacker = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    claims = jwt.decode(fake_entra.user_token(), options={"verify_signature": False})
    unsigned = jwt.encode(claims, None, algorithm="none", headers={"kid": "test"})
    symmetric = jwt.encode(claims, "x" * 32, algorithm="HS256", headers={"kid": "test"})
    for token in [fake_entra.user_token(key=attacker), unsigned, symmetric, "garbage", ""]:
        assert verify(settings, fake_entra, token) is None


def test_allowed_client_ids(settings, fake_entra):
    settings.allowed_client_ids = frozenset({"some-other-app"})
    assert verify(settings, fake_entra, fake_entra.user_token()) is None
    settings.allowed_client_ids = frozenset({CLIENT_APP})
    assert verify(settings, fake_entra, fake_entra.user_token()) is not None


def test_services_need_the_configured_app_role(settings, fake_entra):
    token = fake_entra.app_token(["Mcp.Access"])
    assert verify(settings, fake_entra, token).scopes == []  # app access is off by default
    settings.required_app_role = "Mcp.Access"
    assert verify(settings, fake_entra, token).scopes == [FULL_SCOPE]
    assert verify(settings, fake_entra, fake_entra.app_token(["Other.Role"])).scopes == []


def test_a_users_role_does_not_replace_the_scope(settings, fake_entra):
    """An ID token for this app has the right audience and may have roles, but has no `scp`."""
    settings.required_app_role = "Mcp.Access"
    id_token = fake_entra.user_token(scp=None, roles=["Mcp.Access"])
    assert verify(settings, fake_entra, id_token).scopes == []


def test_unreachable_key_endpoint_is_not_a_401(settings):
    verifier = EntraTokenVerifier(settings, jwks_uri="http://127.0.0.1:1/keys")
    token = jwt.encode({}, "x" * 32, headers={"kid": "test"})
    with pytest.raises(jwt.PyJWKClientConnectionError):
        anyio.run(verifier.verify_token, token)
