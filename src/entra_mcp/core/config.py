"""Entra sign-in settings, read from environment variables or a .env file."""

from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

LOGIN_HOST = "https://login.microsoftonline.com"

CredentialMode = Literal["gcloud", "gcp", "managed_identity", "token_file", "client_secret"]


class EntraSettings(BaseSettings):
    # env_ignore_empty lets a .env line such as `APP_ID_URI=` mean "use the default".
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    entra_tenant_id: str
    entra_client_id: str
    app_id_uri: str = ""

    required_scope: str = "mcp.access"
    required_app_role: str | None = None
    allowed_client_ids: Annotated[frozenset[str], NoDecode] = frozenset()

    public_url: str = "http://localhost:8000/mcp"
    host: str = "127.0.0.1"
    port: int = 8000

    credential_mode: CredentialMode = "gcloud"
    gcp_service_account: str | None = None
    federated_token_file: Path | None = None
    managed_identity_client_id: str | None = None
    entra_client_secret: SecretStr | None = None

    enable_diagnostics: bool = False
    advertise_oauth21: bool = False

    @field_validator("allowed_client_ids", mode="before")
    @classmethod
    def _split_commas(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(part.strip() for part in value.split(",") if part.strip())
        return value

    @field_validator("entra_tenant_id")
    @classmethod
    def _single_tenant(cls, value: str) -> str:
        # With these aliases the issuer differs per user, so the exact issuer check would fail.
        if value in {"common", "organizations", "consumers"}:
            raise ValueError("use your tenant's GUID; this template accepts a single tenant")
        return value

    @field_validator("public_url")
    @classmethod
    def _valid_public_url(cls, value: str) -> str:
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.netloc:
            raise ValueError("must be an http(s) URL")
        if url.path in {"", "/"} or value.endswith("/"):
            raise ValueError("needs a path and no trailing slash, e.g. https://host/mcp")
        if url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1"}:
            raise ValueError("must use https unless it is localhost")
        return value

    @model_validator(mode="after")
    def _check_credentials(self) -> "EntraSettings":
        self.app_id_uri = self.app_id_uri or f"api://{self.entra_client_id}"
        needed = {
            "gcloud": "gcp_service_account",
            "token_file": "federated_token_file",
            "managed_identity": "managed_identity_client_id",
            "client_secret": "entra_client_secret",
        }.get(self.credential_mode)
        if needed and not getattr(self, needed):
            raise ValueError(f"CREDENTIAL_MODE={self.credential_mode} needs {needed.upper()}")
        return self

    @property
    def authority(self) -> str:
        return f"{LOGIN_HOST}/{self.entra_tenant_id}"

    @property
    def issuer(self) -> str:
        """The `iss` value of v2.0 access tokens."""
        return f"{self.authority}/v2.0"

    @property
    def jwks_uri(self) -> str:
        return f"{self.authority}/discovery/v2.0/keys"

    @property
    def authorization_server(self) -> str:
        """The authorization server that MCP clients are sent to for sign-in.

        Both work with PKCE, but only the OAuth 2.1 endpoint says so in its discovery document,
        and some clients refuse to continue without that. Tokens from either have the same issuer.
        """
        return f"{self.authority}/oauth21/2026-08" if self.advertise_oauth21 else self.issuer

    @property
    def full_scope(self) -> str:
        """The scope as clients request it. Tokens carry only the short name."""
        return f"{self.app_id_uri}/{self.required_scope}"
