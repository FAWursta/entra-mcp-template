"""Settings that only this server has. The sign-in settings are in core/config.py."""

from urllib.parse import urlsplit

from pydantic import SecretStr, model_validator

from .core.config import EntraSettings


class Settings(EntraSettings):
    # Add one line per setting. `orders_url: str` is read from ORDERS_URL in .env, and the server
    # refuses to start without it. Give it a default to make it optional.

    # SAP. Fill in all five to get the SAP tools, or none.
    sap_base_url: str = ""
    sap_provider_name: str = ""
    sap_client_id: str = ""
    sap_client_password: SecretStr = SecretStr("")
    sap_scope: str = ""

    @property
    def uses_sap(self) -> bool:
        return bool(self.sap_base_url)

    @model_validator(mode="after")
    def _check_sap(self) -> "Settings":
        values = {
            "SAP_BASE_URL": self.sap_base_url,
            "SAP_PROVIDER_NAME": self.sap_provider_name,
            "SAP_CLIENT_ID": self.sap_client_id,
            "SAP_CLIENT_PASSWORD": self.sap_client_password.get_secret_value(),
            "SAP_SCOPE": self.sap_scope,
        }
        missing = [name for name, value in values.items() if not value]
        if missing and len(missing) < len(values):
            raise ValueError(f"SAP also needs {', '.join(missing)}")
        url = urlsplit(self.sap_base_url)
        local = url.hostname in {"localhost", "127.0.0.1"}
        if self.uses_sap and not (url.scheme == "https" or url.scheme == "http" and local):
            # The SAP password and the user's data go to this address.
            raise ValueError("SAP_BASE_URL must use https unless it is localhost")
        return self
