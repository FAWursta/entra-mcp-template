"""The tools this server offers. This is the file to change.

whoami and my_profile are examples. Keep them while you set up a new server, because they show
whether sign-in and the token swap work. The SAP tool appears only if .env has the SAP settings.
"""

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel

from .core.auth import is_app_only
from .core.caller import current_caller
from .core.entra import EntraClient
from .services.graph import Graph
from .services.sap import Sap
from .settings import Settings

NAME = "entra-mcp"
INSTRUCTIONS = "Tools that act as the signed-in Microsoft Entra ID user."

READ_ONLY = ToolAnnotations(read_only_hint=True)


class Caller(BaseModel):
    kind: str
    name: str | None
    username: str | None
    object_id: str | None
    tenant_id: str
    client_app_id: str
    scopes: list[str]
    roles: list[str]


class Profile(BaseModel):
    id: str
    display_name: str | None
    user_principal_name: str | None
    mail: str | None
    job_title: str | None


class SalesOrder(BaseModel):
    order: str
    customer_number: str
    customer_reference: str
    amount: str
    currency: str
    created_by: str


def register(server: MCPServer, entra: EntraClient, settings: Settings) -> None:
    graph = Graph(entra)

    @server.tool(annotations=READ_ONLY)
    async def whoami() -> Caller:
        """Show who is calling, as read from the validated Entra access token."""
        caller = current_caller()
        claims = caller.claims or {}
        return Caller(
            kind="app" if is_app_only(claims) else "user",
            name=claims.get("name"),
            username=claims.get("preferred_username"),
            object_id=claims.get("oid"),
            tenant_id=claims["tid"],
            client_app_id=caller.client_id,
            scopes=claims.get("scp", "").split(),
            roles=claims.get("roles", []),
        )

    @server.tool(annotations=READ_ONLY)
    async def my_profile() -> Profile:
        """Read the signed-in user's own profile from Microsoft Graph."""
        me = await graph.get("/v1.0/me", ["User.Read"])
        return Profile(
            id=me["id"],
            display_name=me.get("displayName"),
            user_principal_name=me.get("userPrincipalName"),
            mail=me.get("mail"),
            job_title=me.get("jobTitle"),
        )

    if settings.uses_sap:
        add_sap_tools(server, Sap(entra, settings))


def add_sap_tools(server: MCPServer, sap: Sap) -> None:
    @server.tool(annotations=READ_ONLY)
    async def sap_sales_orders() -> list[SalesOrder]:
        """List the SAP sales orders that the signed-in user may see, at most 50."""
        rows = await sap.read("/sap/opu/odata/sap/API_SALES_ORDER_SRV/A_SalesOrder", top="50")
        return [
            SalesOrder(
                order=row["SalesOrder"],
                customer_number=row["SoldToParty"],
                customer_reference=row["PurchaseOrderByCustomer"],
                amount=row["TotalNetAmount"],
                currency=row["TransactionCurrency"],
                created_by=row["CreatedByUser"],
            )
            for row in rows
        ]
