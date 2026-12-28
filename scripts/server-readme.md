# entra-mcp

DESCRIPTION

Only people signed in through Microsoft Entra ID can use this MCP server, and it calls other systems as the person who is using it. It stores no Entra client secret. It proves its identity to Entra with a short-lived token from a Google service account.

## Run it

Set it up once with [docs/new-server.md](docs/new-server.md). Then start the server:

```bash
uv run entra-mcp
```

In another terminal, sign in and call every tool:

```bash
uv run scripts/client.py --client-id CLIENT_APP_ID
```

Run the tests. They use a fake Entra tenant, so they need no setup:

```bash
uv run pytest
```

## Where things are

| Path | What it is |
| --- | --- |
| `src/entra_mcp/tools.py` | The tools. Start here. |
| `src/entra_mcp/services/` | One file per system that the tools call. |
| `src/entra_mcp/settings.py` | Settings that only this server has. |
| `src/entra_mcp/core/` | Entra sign-in and federation, from the template. Don't change it here. |

To connect SAP, see [docs/sap-setup.md](docs/sap-setup.md). For deployment, other MCP clients and troubleshooting, see [docs/reference.md](docs/reference.md).
