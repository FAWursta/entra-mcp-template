# New server checklist

Do these in order. Each step ends with something you can check.

## 1. Name it

Run `uv run scripts/new_server.py`. If that file is gone, this step is done.

**Check:** `src/` has a folder with your server's name.

## 2. Give it a Google service account

Use a new service account for each server, so that one server's access can't be used by another. It needs no roles.

```bash
gcloud services enable iamcredentials.googleapis.com
```

```bash
gcloud iam service-accounts create entra-mcp
```

Let yourself create tokens for it, for testing on your laptop. `SA_EMAIL` is `entra-mcp@PROJECT_ID.iam.gserviceaccount.com`.

```bash
gcloud iam service-accounts add-iam-policy-binding SA_EMAIL --member=user:YOUR_EMAIL --role=roles/iam.serviceAccountTokenCreator
```

**Check:** this prints a long token. A new role can take a few minutes to work.

```bash
gcloud auth print-identity-token --impersonate-service-account=SA_EMAIL --audiences=api://AzureADTokenExchange
```

## 3. Set up Entra

Follow [entra-portal-setup.md](entra-portal-setup.md). It creates the server app, makes Entra trust the service account, and creates a client app to test with. To do the same with commands, run `az login` and then:

```bash
scripts/setup-entra.sh --gcp-service-account SA_EMAIL --grant-consent
```

`--grant-consent` approves Graph `User.Read` for everyone in the tenant and needs an admin.

If you already have a client app from another server, you can use it here too. Give it permission for this server's `mcp.access`.

**Check:** you have a tenant ID, a server app ID and a client app ID.

## 4. Fill in `.env` and test

Put the tenant ID, the server app ID and the service account in `.env`. Start the server:

```bash
uv run entra-mcp
```

In another terminal, in the same folder:

```bash
uv run scripts/client.py --client-id CLIENT_APP_ID
```

**Check:** `federation_check` says `"entra_accepted": true`, and `my_profile` shows your name. Sign-in, federation and the token swap all work now. If something fails, see the troubleshooting table in [reference.md](reference.md).

## 5. Add your own tools

1. For each system you call, add a file in `services/`. Copy `graph.py`, or `sap.py` if the system has its own tokens. For SAP itself, follow [sap-setup.md](sap-setup.md).
2. If it needs a setting, such as an address, add it to `settings.py`, `.env` and `.env.example`.
3. Add the tools to `tools.py`, and change `INSTRUCTIONS` to say what the server is for.
4. Add tests to `tests/test_tools.py`.

[reference.md](reference.md#add-a-tool) has an example.

**Check:** `uv run pytest` passes.

## 6. Before other people use it

- Set `ENABLE_DIAGNOSTICS=false`.
- Remove `whoami` and `my_profile` if you don't need them, with their tests. If nothing uses Graph, also remove `services/graph.py` and the Graph permission in Entra.
- Remove SAP if you don't use it: `services/sap.py`, the SAP parts of `tools.py`, `settings.py` and `.env.example`, `tests/test_sap.py`, `examples/oauth-saml-server` and `docs/sap-setup.md`.
- Delete `examples/adk` if you don't need the chat page.
- Set `ALLOWED_CLIENT_IDS` to the client apps that may call the server.
- Deploy it. See [Deploy to Cloud Run](reference.md#deploy-to-cloud-run).
