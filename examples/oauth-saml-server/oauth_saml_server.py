# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "httpx2>=2.18,<3",
#     "pydantic-settings>=2.16,<3",
#     "python-multipart>=0.0.20,<1",
#     "signxml>=5.4,<6",
#     "starlette>=1,<2",
#     "uvicorn>=0.57,<1",
# ]
# ///
"""A stand-in for SAP S/4HANA, for testing.

uv run examples/oauth-saml-server/oauth_saml_server.py

To run it on Cloud Run, see docs/sap-setup.md.

It has the two SAP addresses that an MCP server needs: the one that swaps Entra's proof of who
the user is for an SAP token, and the sales orders. It checks Entra's signature for real. The
orders are made up.
"""

import base64
import binascii
import logging
import secrets
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
import uvicorn
from cryptography import x509
from lxml import etree
from pydantic import ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from signxml import SignatureConfiguration, SignatureMethod, XMLVerifier
from signxml.exceptions import SignXMLException
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

logger = logging.getLogger("oauth-saml-server")

TOKEN_PATH = "/sap/bc/sec/oauth2/token"  # noqa: S105
ORDERS_PATH = "/sap/opu/odata/sap/API_SALES_ORDER_SRV/A_SalesOrder"
SAML_GRANT = "urn:ietf:params:oauth:grant-type:saml2-bearer"
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
TOKEN_LIFETIME = 3600
CLOCK_SKEW = 120
MAX_ASSERTION = 100_000

NS = {
    "saml": "urn:oasis:names:tc:SAML:2.0:assertion",
    "md": "urn:oasis:names:tc:SAML:2.0:metadata",
    "ds": "http://www.w3.org/2000/09/xmldsig#",
}

ORDERS = [
    # SAP user, order, customer number, customer's reference, amount, currency, date
    ("SALES_EAST", "4711", "10100001", "HARBOR-118", "12500.00", "USD", "2026-11-03"),
    ("SALES_EAST", "4712", "10100007", "CLINIC-0092", "830.50", "USD", "2026-11-19"),
    ("SALES_WEST", "5801", "17100003", "RW-2231", "4275.00", "USD", "2026-10-28"),
    ("SALES_WEST", "5802", "17100010", "MESA-77", "96000.00", "USD", "2026-11-12"),
    ("SALES_WEST", "5803", "17100021", "BAYPRINT-5", "310.25", "USD", "2026-12-01"),
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).parent / ".env", env_ignore_empty=True, extra="ignore"
    )

    # What an SAP admin gets from the Entra admin: where the trusted certificates are.
    entra_metadata_url: str

    # This SAP's own names. Entra must have the same ones.
    sap_provider_name: str = "https://oauth-saml-server.example"
    sap_base_url: str = "http://localhost:8002"

    # The technical SAP user that the MCP server signs in with, and what it may read.
    sap_client_id: str = "MCP_CLIENT"
    sap_client_password: str
    sap_scope: str = "API_SALES_ORDER_SRV_0001"

    # The email addresses on each SAP account, separated by commas.
    sales_east_emails: str = ""
    sales_west_emails: str = ""

    # Where to listen: only this computer by default. On Cloud Run, the Dockerfile sets HOST
    # and Cloud Run sets PORT.
    host: str = "127.0.0.1"
    port: int = 8002

    @field_validator("entra_metadata_url")
    @classmethod
    def _from_microsoft(cls, value: str) -> str:
        if not value.startswith("https://login.microsoftonline.com/"):
            raise ValueError("must be the App Federation Metadata Url from the Entra admin center")
        return value

    @property
    def token_endpoint(self) -> str:
        return self.sap_base_url.rstrip("/") + TOKEN_PATH

    @property
    def accounts(self) -> dict[str, str]:
        """Email address to SAP user name."""
        emails = {"SALES_EAST": self.sales_east_emails, "SALES_WEST": self.sales_west_emails}
        return {
            email.strip().lower(): user
            for user, addresses in emails.items()
            for email in addresses.split(",")
            if email.strip()
        }


@dataclass
class Trust:
    """The identity provider that this SAP accepts."""

    issuer: str
    certificates: list[x509.Certificate]


class Refused(Exception):
    def __init__(self, error: str, reason: str, status: int = 400) -> None:
        super().__init__(reason)
        self.error = error
        self.status = status


def parse_xml(data: bytes) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_comments=True)
    root = etree.fromstring(data, parser)
    if root.getroottree().docinfo.doctype:
        raise ValueError("a DOCTYPE is not allowed")
    return root


def read_metadata(data: bytes) -> Trust:
    root = parse_xml(data)
    path = "md:IDPSSODescriptor/md:KeyDescriptor[@use='signing']//ds:X509Certificate"
    certificates = [
        x509.load_der_x509_certificate(base64.b64decode(node.text or ""))
        for node in root.iterfind(path, NS)
    ]
    issuer = root.get("entityID")
    if not issuer or not certificates:
        raise ValueError("no identity provider in this metadata document")
    return Trust(issuer, certificates)


def signed_part(root: etree._Element, trust: Trust) -> etree._Element:
    """The element that a trusted certificate signed. Everything outside it could be forged."""
    rules = SignatureConfiguration(
        location="./", signature_methods=frozenset({SignatureMethod.RSA_SHA256})
    )
    for certificate in trust.certificates:
        try:
            result = XMLVerifier().verify(root, x509_cert=certificate, expect_config=rules)
        except (SignXMLException, ValueError, etree.LxmlError):
            continue
        if result.signed_xml is not None:
            return result.signed_xml
    raise Refused("invalid_grant", "the assertion isn't signed by the trusted identity provider")


def parse_time(value: str | None) -> float:
    try:
        moment = datetime.fromisoformat(value or "")
    except ValueError as error:
        raise Refused("invalid_grant", "the assertion has a time missing") from error
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()


def sap_date(day: str) -> str:
    """SAP's OData services write a date as the milliseconds since 1970."""
    return f"/Date({int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp()) * 1000})/"


def check_assertion(encoded: str, settings: Settings, trust: Trust) -> str:
    """Do SAP's checks on a SAML assertion and return the user's email address."""
    try:
        data = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        root = parse_xml(data)
    except (ValueError, binascii.Error, etree.LxmlError) as error:
        raise Refused("invalid_grant", f"the assertion can't be read: {error}") from error

    assertion = signed_part(root, trust)
    if assertion.tag != f"{{{NS['saml']}}}Assertion":
        raise Refused("invalid_grant", "what was signed is not a SAML 2.0 assertion")
    logger.info("  signed by Entra: yes")

    issuer = assertion.findtext("saml:Issuer", namespaces=NS)
    if issuer != trust.issuer:
        raise Refused("invalid_grant", f"the issuer is {issuer}, but SAP trusts {trust.issuer}")

    now = time.time()
    conditions = assertion.find("saml:Conditions", NS)
    if conditions is None:
        raise Refused("invalid_grant", "the assertion has no conditions")
    if now < parse_time(conditions.get("NotBefore")) - CLOCK_SKEW:
        raise Refused("invalid_grant", "the assertion isn't valid yet")
    if now >= parse_time(conditions.get("NotOnOrAfter")) + CLOCK_SKEW:
        raise Refused("invalid_grant", "the assertion has expired")

    audiences = [a.text for a in conditions.iterfind("saml:AudienceRestriction/saml:Audience", NS)]
    if settings.sap_provider_name not in audiences:
        name = settings.sap_provider_name
        raise Refused("invalid_grant", f"the assertion is for {audiences}, but this is {name}")
    logger.info("  meant for this SAP: yes")

    recipients = []
    for confirmation in assertion.iterfind("saml:Subject/saml:SubjectConfirmation", NS):
        details = confirmation.find("saml:SubjectConfirmationData", NS)
        if confirmation.get("Method") != BEARER or details is None:
            continue
        recipients.append(details.get("Recipient"))
        in_time = now < parse_time(details.get("NotOnOrAfter")) + CLOCK_SKEW
        if details.get("Recipient") == settings.token_endpoint and in_time:
            break
    else:
        raise Refused(
            "invalid_grant",
            "attribute 'Recipient' of element 'SubjectConfirmationData' is invalid: it is "
            f"{recipients}, but the token address is {settings.token_endpoint}",
        )

    email = assertion.findtext("saml:Subject/saml:NameID", namespaces=NS)
    if not email:
        raise Refused("invalid_grant", "the assertion names no user")
    return email.strip()


def read_basic_auth(header: str) -> tuple[str, str]:
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic":
        return "", ""
    try:
        name, _, password = base64.b64decode(encoded, validate=True).decode().partition(":")
    except (ValueError, binascii.Error):
        return "", ""
    return name, password


def build_app(settings: Settings, trust: Trust) -> Starlette:
    sessions: dict[str, tuple[str, float]] = {}  # SAP token to SAP user and expiry

    def swap(authorization: str, form: dict[str, Any]) -> str:
        """Check everything in the request and return the SAP user to issue a token for."""
        name, password = read_basic_auth(authorization)
        known = secrets.compare_digest(name.encode(), settings.sap_client_id.encode())
        right = secrets.compare_digest(password.encode(), settings.sap_client_password.encode())
        if not (known and right) or form.get("client_id", name) != name:
            raise Refused("invalid_client", "wrong SAP client ID or password", 401)
        logger.info("  MCP server's SAP password: correct")
        if form.get("grant_type") != SAML_GRANT:
            raise Refused("unsupported_grant_type", "only the SAML 2.0 bearer grant is active")
        if form.get("scope") != settings.sap_scope:
            raise Refused("invalid_scope", f"this client may only ask for {settings.sap_scope}")
        assertion = form.get("assertion")
        if not isinstance(assertion, str) or not 0 < len(assertion) <= MAX_ASSERTION:
            raise Refused("invalid_request", "the assertion is missing or too long")

        email = check_assertion(assertion, settings, trust)
        sap_user = settings.accounts.get(email.lower())
        if not sap_user:
            raise Refused("invalid_grant", f"No user found with {email}")
        logger.info("  user: %s is %s in SAP", email, sap_user)
        return sap_user

    async def token(request: Request) -> Response:
        logger.info("The MCP server asks for an SAP token")
        try:
            form = dict(await request.form())
            sap_user = swap(request.headers.get("authorization", ""), form)
        except Refused as error:
            logger.warning("  REFUSED (%s): %s", error.error, error)
            return JSONResponse(
                {"error": error.error, "error_description": str(error)}, error.status
            )
        for old in [key for key, (_, expiry) in sessions.items() if expiry < time.time()]:
            del sessions[old]
        sap_token = secrets.token_urlsafe(32)
        sessions[sap_token] = (sap_user, time.time() + TOKEN_LIFETIME)
        logger.info("  gave out an SAP token for %s", sap_user)
        return JSONResponse(
            {
                "access_token": sap_token,
                "token_type": "Bearer",
                "expires_in": str(TOKEN_LIFETIME),
                "scope": settings.sap_scope,
            },
            headers={"Cache-Control": "no-store"},
        )

    async def orders(request: Request) -> Response:
        scheme, _, sap_token = request.headers.get("authorization", "").partition(" ")
        sap_user, expiry = sessions.get(sap_token, ("", 0.0))
        if scheme.lower() != "bearer" or not sap_user or expiry < time.time():
            logger.warning("Sales orders: REFUSED, no valid SAP token")
            return JSONResponse({"error": {"code": "401"}}, 401)
        rows = [
            {
                "SalesOrder": order,
                "CreatedByUser": owner,
                "SoldToParty": customer,
                "PurchaseOrderByCustomer": reference,
                "TotalNetAmount": amount,
                "TransactionCurrency": currency,
                "CreationDate": sap_date(date),
            }
            for owner, order, customer, reference, amount, currency, date in ORDERS
            if owner == sap_user
        ]
        logger.info("Sales orders: showed %s their %s orders", sap_user, len(rows))
        return JSONResponse({"d": {"results": rows}})

    return Starlette(
        routes=[
            Route(TOKEN_PATH, token, methods=["POST"]),
            Route(ORDERS_PATH, orders, methods=["GET"]),
        ]
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    try:
        settings = Settings()
    except ValidationError as error:
        problems = [f"{str(e['loc'][0]).upper()}: {e['msg']}" for e in error.errors()]
        sys.exit("Fix the settings in .env, or on Cloud Run, first.\n" + "\n".join(problems))
    response = httpx2.get(settings.entra_metadata_url, timeout=15)
    response.raise_for_status()
    trust = read_metadata(response.content)
    logger.info("OAuth SAML server on %s", settings.sap_base_url)
    logger.info("It trusts %s, certificates: %s", trust.issuer, len(trust.certificates))
    for email, user in settings.accounts.items():
        logger.info("SAP account %s: %s", user, email)
    uvicorn.run(
        build_app(settings, trust),
        host=settings.host,
        port=settings.port,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
