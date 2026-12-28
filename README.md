# Entra ID MCP server template

Start here to build an MCP server that people sign in to with Microsoft Entra ID. The server calls other systems as the person using it, and it stores no Entra client secret. It proves its identity to Entra with a short-lived token from a Google service account. It runs on your laptop first and on Cloud Run later.

## Start a new server

1. On GitHub, select **Use this template** and clone your new repository. Without GitHub, copy this folder, but leave out `.env` and `.venv`.

2. In the new copy, run the setup command with your server's name. You need [uv](https://docs.astral.sh/uv/).

   ```bash
   uv run scripts/new_server.py sap-mcp --description "Reads SAP orders as the signed-in user"
   ```

   It puts the name everywhere, starts a `.env` file and a README, and deletes itself.

3. Follow [docs/new-server.md](docs/new-server.md) from step 2. It covers Google, Entra, the first test and your own tools.

## What you change and what you don't

| Path | What it is | Change it? |
| --- | --- | --- |
| `src/entra_mcp/tools.py` | What the server can do | Yes, this is your work |
| `src/entra_mcp/services/` | One file per system that the tools call. `graph.py` is for systems that accept Entra's tokens, `sap.py` for ones with their own. | Add one per system |
| `src/entra_mcp/settings.py` | Settings that only your server has | When you need one |
| `src/entra_mcp/core/` | Sign-in checks, the server's Google token and the token swap | No |

```
MCP client --(1) sign in--> Entra ID
MCP client --(2) user token--> core: checks signature, issuer, audience, tenant, scope
core --(3) user token + Google token--> Entra ID
services --(4) swapped token--> the other system, as the user
```

The template is also a working server with three tools: `whoami`, `my_profile` and `federation_check`. `examples/adk` is a chat page for trying a server out.

A fourth tool, `sap_sales_orders`, appears when the SAP settings are in `.env`. `examples/oauth-saml-server` stands in for SAP, so you can test it without one. See [docs/sap-setup.md](docs/sap-setup.md).

## Fix something in the template

Servers made from the template are copies, so a fix here does not reach them by itself. If you fix `core/`, raise `TEMPLATE_VERSION` in `core/__init__.py` and copy `core/`, `tests/core/` and `tests/conftest.py` to each server. In the tests, change `entra_mcp` to that server's package name. Files in `core/` don't mention the name.

Run `uv run pytest` before you share a change. It also runs the setup command on a copy.
