"""Outbound: how this server proves its own identity to Entra.

Federated modes return a short-lived token from another identity provider. Entra accepts it in
place of a client secret because the app registration has a matching federated identity
credential (issuer, subject and audience). Nothing long-lived is stored with the server.
"""

import logging
import subprocess
from collections.abc import Callable
from pathlib import Path

import httpx2
import msal
import requests
from mcp.server.mcpserver.exceptions import ToolError

from .config import EntraSettings

logger = logging.getLogger(__name__)

TOKEN_EXCHANGE_AUDIENCE = "api://AzureADTokenExchange"  # noqa: S105
GCP_IDENTITY_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity"
)


class FederationError(ToolError):
    """The server could not obtain its own federated token. Safe to show to the caller."""


def gcp_assertion() -> str:
    """ID token of the Google service account attached to this workload."""
    try:
        response = httpx2.get(
            GCP_IDENTITY_URL,
            params={"audience": TOKEN_EXCHANGE_AUDIENCE},
            headers={"Metadata-Flavor": "Google"},
            timeout=5,
        )
        response.raise_for_status()
    except httpx2.HTTPError as error:
        raise FederationError(f"Google metadata server gave no identity token: {error}") from error
    logger.info("Google: the metadata server gave a new proof of this server's identity.")
    return response.text.strip()


def gcloud_assertion(service_account: str) -> Callable[[], str]:
    """The same token as gcp_assertion, for a laptop. Uses the developer's own gcloud login.

    The developer needs the Service Account Token Creator role on the service account.
    """
    command = [
        "gcloud",
        "auth",
        "print-identity-token",
        f"--impersonate-service-account={service_account}",
        f"--audiences={TOKEN_EXCHANGE_AUDIENCE}",
    ]

    def fetch() -> str:
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=30)  # noqa: S603
        except FileNotFoundError as error:
            raise FederationError("gcloud is not installed or not on PATH") from error
        except subprocess.TimeoutExpired as error:
            raise FederationError("gcloud did not answer. Try 'gcloud auth login'.") from error
        if result.returncode != 0:
            # The full text names the developer's account, so it goes to the log, not the caller.
            logger.error("gcloud failed: %s", result.stderr.strip())
            lines = result.stderr.strip().splitlines() or ["no details"]
            error_line = next((line for line in lines if line.startswith("ERROR:")), lines[-1])
            reason = error_line.removeprefix("ERROR: ").split(". ")[0]
            raise FederationError(f"gcloud gave no identity token: {reason}. See the server log.")
        logger.info(
            "Google: gcloud gave a new proof of this server's identity, as %s. It is reused "
            "for 50 minutes.",
            service_account,
        )
        return result.stdout.strip()

    # gcloud takes a second or two and its tokens last an hour, so reuse each one for 50 minutes.
    return msal.AutoRefresher(fetch, expires_in=3000)


def managed_identity_assertion(client_id: str) -> Callable[[], str]:
    """Token of an Azure user-assigned managed identity. Entra rejects system-assigned ones."""
    client = msal.ManagedIdentityClient(
        msal.UserAssignedManagedIdentity(client_id=client_id), http_client=requests.Session()
    )

    def fetch() -> str:
        result = client.acquire_token_for_client(resource=TOKEN_EXCHANGE_AUDIENCE)
        if "access_token" not in result:
            detail = result.get("error_description") or result.get("error")
            raise FederationError(f"Managed identity gave no token: {detail}")
        logger.info("Azure: the managed identity gave a new proof of this server's identity.")
        return result["access_token"]

    return fetch


def file_assertion(path: Path) -> Callable[[], str]:
    """Token in a file that something else keeps fresh. Read on every use, so rotation works."""

    def fetch() -> str:
        try:
            token = path.read_text().strip()
        except OSError as error:
            raise FederationError(f"Cannot read {path}: {error.strerror}") from error
        if not token:
            raise FederationError(f"{path} is empty")
        logger.info("Read this server's proof of identity from its token file.")
        return token

    return fetch


def federated_assertion(settings: EntraSettings) -> Callable[[], str] | None:
    """The function that fetches this server's federated token, or None in client_secret mode."""
    match settings.credential_mode:
        case "gcloud":
            return gcloud_assertion(settings.gcp_service_account or "")
        case "gcp":
            return gcp_assertion
        case "managed_identity":
            return managed_identity_assertion(settings.managed_identity_client_id or "")
        case "token_file":
            return file_assertion(settings.federated_token_file or Path())
        case "client_secret":
            return None
