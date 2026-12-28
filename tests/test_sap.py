"""Both SAP swaps, from the MCP client to the OAuth SAML server.

Only Entra's signature is made here.

Delete this file if you delete services/sap.py or examples/oauth-saml-server.
"""

import base64
import datetime as dt
import logging
import re

import httpx2
import pytest
from conftest import CLIENT_APP, TENANT, call, free_port
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from lxml import etree
from oauth_saml_server import ORDERS_PATH, TOKEN_PATH, build_app, read_metadata
from oauth_saml_server import Settings as SamlServerSettings
from pydantic import ValidationError
from signxml import CanonicalizationMethod, XMLSigner

from entra_mcp import tools
from entra_mcp.settings import Settings

ISSUER = f"https://sts.windows.net/{TENANT}/"
PROVIDER = "https://oauth-saml-server.example"
PASSWORD = "test-only"
SAML = "urn:oasis:names:tc:SAML:2.0:assertion"


class Signer:
    """The part of Entra that signs SAML assertions."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Fake Entra")])
        now = dt.datetime.now(dt.UTC)
        self.certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=1))
            .sign(self.key, hashes.SHA256())
        )

    def metadata(self) -> bytes:
        der = self.certificate.public_bytes(serialization.Encoding.DER)
        return f"""<EntityDescriptor xmlns="urn:oasis:names:tc:SAML:2.0:metadata"
            entityID="{ISSUER}"><IDPSSODescriptor><KeyDescriptor use="signing">
            <KeyInfo xmlns="http://www.w3.org/2000/09/xmldsig#"><X509Data><X509Certificate>
            {base64.b64encode(der).decode()}</X509Certificate></X509Data></KeyInfo>
            </KeyDescriptor></IDPSSODescriptor></EntityDescriptor>""".encode()

    def sign(self, assertion: bytes) -> bytes:
        signer = XMLSigner(c14n_algorithm=CanonicalizationMethod.EXCLUSIVE_XML_CANONICALIZATION_1_0)
        root = etree.fromstring(assertion)
        signed = signer.sign(root, key=self.key, cert=[self.certificate], reference_uri="_1")
        return etree.tostring(signed)


def assertion(recipient: str, email: str = "ada@example.com", **changes) -> bytes:
    now = dt.datetime.now(dt.UTC)
    values = {
        "issuer": ISSUER,
        "audience": PROVIDER,
        "recipient": recipient,
        "start": now - dt.timedelta(minutes=5),
        "end": now + dt.timedelta(hours=1),
    } | changes
    start, end = (f"{values[name]:%Y-%m-%dT%H:%M:%S.000Z}" for name in ("start", "end"))
    return f"""<Assertion ID="_1" IssueInstant="{start}" Version="2.0" xmlns="{SAML}"
        ><Issuer>{values["issuer"]}</Issuer><Signature Id="placeholder"
        xmlns="http://www.w3.org/2000/09/xmldsig#"/><Subject><NameID>{email}</NameID
        ><SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer"
        ><SubjectConfirmationData NotOnOrAfter="{end}" Recipient="{values["recipient"]}"
        /></SubjectConfirmation></Subject><Conditions NotBefore="{start}" NotOnOrAfter="{end}"
        ><AudienceRestriction><Audience>{values["audience"]}</Audience></AudienceRestriction
        ></Conditions></Assertion>""".encode()


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


@pytest.fixture(scope="session")
def signer() -> Signer:
    return Signer()


@pytest.fixture
def sap(serve, signer) -> SamlServerSettings:
    port = free_port()
    settings = SamlServerSettings(
        _env_file=None,
        entra_metadata_url="https://login.microsoftonline.com/test",
        sap_base_url=f"http://localhost:{port}",
        sap_client_password=PASSWORD,
        sales_east_emails="ada@example.com, ada@home.example",
        sales_west_emails="Grace@Example.com",
    )
    serve(build_app(settings, read_metadata(signer.metadata())), port)
    return settings


@pytest.fixture
def settings(settings, sap) -> Settings:
    return Settings(
        _env_file=None,
        sap_base_url=sap.sap_base_url,
        sap_provider_name=PROVIDER,
        sap_client_id=sap.sap_client_id,
        sap_client_password=PASSWORD,
        sap_scope=sap.sap_scope,
        **settings.model_dump(),
    )


@pytest.fixture
def live_server(start, fake_entra, signer, sap) -> str:
    """Entra puts the sign-in name of the user whose token it was given in the assertion."""

    def saml(request: dict[str, str]) -> str:
        user = fake_entra.read(request["assertion"])["preferred_username"]
        return encode(signer.sign(assertion(sap.token_endpoint, user)))

    fake_entra.saml = saml
    return start(tools.register)


def orders_of(url: str, token: str, times: int = 1) -> list[str]:
    result = call(url, token, "sap_sales_orders", times)
    assert not result.is_error, result.content
    return [row["order"] for row in result.structured_content["result"]]


def test_each_user_gets_their_own_orders(live_server, fake_entra):
    ada = fake_entra.user_token()
    grace = fake_entra.user_token(oid="grace", sub="g", preferred_username="grace@example.com")
    assert orders_of(live_server, ada) == ["4711", "4712"]
    assert orders_of(live_server, grace) == ["5801", "5802", "5803"]
    assert orders_of(live_server, ada) == ["4711", "4712"]


def test_the_sap_token_is_reused(live_server, fake_entra):
    orders_of(live_server, fake_entra.user_token(), times=3)
    assert len(fake_entra.token_requests) == 1


def test_the_log_shows_each_step_and_no_tokens(live_server, fake_entra, caplog):
    caplog.set_level(logging.INFO, logger="entra_mcp")
    orders_of(live_server, fake_entra.user_token(), times=2)
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("entra_mcp")]
    steps = [
        f"Call from ada@example.com through app {CLIENT_APP}. Entra token checked",
        "Read this server's proof of identity",
        f"Entra swapped the user's token for a SAML assertion for {PROVIDER}.",
        "SAP swapped the SAML assertion for an SAP token, good for 60 minutes.",
        "SAP: read 2 rows from",
        "Call from ada@example.com",
        "SAP: reused this user's SAP token, so no swaps.",
        "SAP: read 2 rows from",
    ]
    assert len(lines) == len(steps), lines
    assert all(map(str.startswith, lines, steps)), lines
    # Tokens and assertions are long runs of letters, digits, - and _. No line may hold one.
    assert [line for line in lines if re.search(r"[\w-]{40,}", line)] == []
    assert PASSWORD not in "\n".join(lines)


def test_a_user_without_an_sap_account_is_refused(live_server, fake_entra):
    token = fake_entra.user_token(preferred_username="bob@example.com")
    result = call(live_server, token, "sap_sales_orders")
    assert result.is_error
    assert "no SAP account" in result.content[0].text


def test_a_lost_sap_token_is_replaced(start, settings, fake_entra, fake_api):
    """SAP answers 401 to a token it no longer knows. The server signs in again, once."""
    fake_api.responses[TOKEN_PATH] = (200, {"access_token": "sap-token", "expires_in": "3600"})
    fake_api.responses[ORDERS_PATH] = (401, {"detail": "internal"})
    settings.sap_base_url = fake_api.url
    result = call(start(tools.register), fake_entra.user_token(), "sap_sales_orders")
    assert "HTTP 401" in result.content[0].text
    assert "internal" not in result.content[0].text
    assert [path.split("?")[0] for _, path, _ in fake_api.requests] == [TOKEN_PATH, ORDERS_PATH] * 2
    # Only the SAP token goes to SAP's data, and only the server's own sign-in to the token address.
    sent = [headers["authorization"].split()[0] for _, _, headers in fake_api.requests]
    assert sent == ["Basic", "Bearer"] * 2
    assert fake_api.requests[1][2]["authorization"] == "Bearer sap-token"


def test_the_sap_tool_is_hidden_without_sap_settings(start, settings, fake_entra):
    settings.sap_base_url = ""
    assert call(start(tools.register), fake_entra.user_token(), "sap_sales_orders").is_error


@pytest.mark.parametrize(
    "changes",
    [
        {"sap_base_url": "https://sap.example"},
        {"sap_base_url": "http://sap.example", "sap_client_password": "x"},
    ],
    ids=["password missing", "not https"],
)
def test_bad_sap_settings_stop_the_server(changes):
    values = {"sap_provider_name": "p", "sap_client_id": "c", "sap_scope": "s"} | changes
    with pytest.raises(ValidationError, match="SAP"):
        Settings(
            _env_file=None,
            entra_tenant_id="t",
            entra_client_id="a",
            credential_mode="gcp",
            **values,
        )


# The rest tests the OAuth SAML server itself. If it accepted anything, the tests above would
# prove nothing.


def swap(
    sap: SamlServerSettings, proof: str, password: str = PASSWORD, **changes
) -> httpx2.Response:
    form = {
        "grant_type": "urn:ietf:params:oauth:grant-type:saml2-bearer",
        "assertion": proof,
        "client_id": sap.sap_client_id,
        "scope": sap.sap_scope,
    } | changes
    return httpx2.post(sap.token_endpoint, auth=(sap.sap_client_id, password), data=form)


def test_saml_server_accepts_a_good_assertion(sap, signer):
    assert swap(sap, encode(signer.sign(assertion(sap.token_endpoint)))).status_code == 200


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"issuer": "https://sts.windows.net/other/"}, "issuer"),
        ({"audience": "https://another-sap.example"}, "this is https://oauth-saml-server.example"),
        ({"recipient": "https://another-sap.example/token"}, "Recipient"),
        ({"end": dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)}, "expired"),
        ({"start": dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)}, "isn't valid yet"),
        ({"email": "bob@example.com"}, "No user found"),
    ],
    ids=lambda value: next(iter(value)) if isinstance(value, dict) else "",
)
def test_saml_server_refuses_wrong_details(sap, signer, changes, reason):
    proof = assertion(**({"recipient": sap.token_endpoint} | changes))
    response = swap(sap, encode(signer.sign(proof)))
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_grant"
    assert reason in response.json()["error_description"]


def test_saml_server_refuses_forgeries(sap, signer):
    good = assertion(sap.token_endpoint)
    signed = signer.sign(good)
    forgeries = {
        "not signed": good.replace(b'<Signature Id="placeholder"', b'<Other Id="placeholder"'),
        "signed by someone else": Signer().sign(good),
        "name changed afterwards": signed.replace(b"ada@example.com", b"grace@example.com"),
        "signature without a value": good,
        "not XML": b"hello",
        "DOCTYPE": b"<!DOCTYPE a [<!ENTITY b 'c'>]>" + signed,
    }
    for name, proof in forgeries.items():
        response = swap(sap, encode(proof))
        assert (response.status_code, response.json()["error"]) == (400, "invalid_grant"), name


def test_saml_server_reads_only_the_signed_part(sap, signer):
    """A forged assertion wrapped around a real one must not change who the user is."""
    real = signer.sign(assertion(sap.token_endpoint, "ada@example.com"))
    signature = re.search(rb"<Signature .*</Signature>", real, re.DOTALL).group()
    forged = assertion(sap.token_endpoint, "grace@example.com").replace(b'"_1"', b'"_2"')
    forged = re.sub(rb"<Signature .*?/>", lambda _: signature, forged, flags=re.DOTALL)
    inside = b"<Advice>" + real.replace(signature, b"") + b"</Advice></Assertion>"
    forged = forged.replace(b"</Assertion>", inside)

    response = swap(sap, encode(forged))
    assert response.status_code == 200  # the signature is genuine, but it covers only Ada's part
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    rows = httpx2.get(sap.sap_base_url + ORDERS_PATH, headers=headers).json()["d"]["results"]
    assert {row["CreatedByUser"] for row in rows} == {"SALES_EAST"}


def test_saml_server_checks_the_mcp_server_too(sap, signer):
    proof = encode(signer.sign(assertion(sap.token_endpoint)))
    assert swap(sap, proof, password="wrong").json()["error"] == "invalid_client"
    assert swap(sap, proof, scope="EVERYTHING").json()["error"] == "invalid_scope"
    assert swap(sap, proof, grant_type="password").json()["error"] == "unsupported_grant_type"


def test_saml_server_shows_nothing_without_an_sap_token(sap, fake_entra):
    for header in ({}, {"Authorization": f"Bearer {fake_entra.user_token()}"}):
        assert httpx2.get(sap.sap_base_url + ORDERS_PATH, headers=header).status_code == 401
