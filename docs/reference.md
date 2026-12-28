# Reference

## Add a tool

A tool is a function inside `register` in `src/entra_mcp/tools.py`. A service file gets the token and makes the call, so tools never handle tokens. For another Graph call, add this:

```python
@server.tool(annotations=READ_ONLY)
async def my_manager() -> str:
    """Show the signed-in user's manager."""
    manager = await graph.get("/v1.0/me/manager", ["User.Read.All"])
    return manager["displayName"]
```

Add the same permission to the server's app registration under API permissions, then consent to it.

For another system, add a file in `services/`. What to copy and change depends on the tokens that the system accepts:

- **Entra tokens**, such as your own APIs or Dynamics 365. Copy `services/graph.py` and change `BASE_URL`, the name in the messages, and the scopes. If the address differs between test and production, add it to `settings.py` and pass it to the class in `register`.
- **Its own tokens**, such as SAP. The system has to trust Entra first. Copy `services/sap.py`, which does the second swap, and see [sap-setup.md](sap-setup.md).

Two rules keep this safe:

- Never send the user's original token to another system. It is valid only for this server.
- `ServiceError` messages reach the user, so keep response bodies and internal addresses in the log. The SDK hides the text of any other exception.

## Use another MCP client locally

Most MCP clients cannot sign in to Entra for a `localhost` server by themselves. They send the server's URL in the OAuth `resource` parameter, and Entra rejects the sign-in with `AADSTS9010010` unless that URL is also the app's Application ID URI. Entra only accepts URLs there on a domain you have verified.

Instead, get a token with the sample client and give it to the MCP client as a header. For Claude Code:

```bash
claude mcp add --transport http entra http://localhost:8000/mcp --header "Authorization: Bearer $(uv run scripts/client.py --client-id CLIENT_APP_ID --print-token)"
```

The token lasts about an hour. After that, run `claude mcp remove entra` and add it again.

## Federation

Entra compares the issuer, subject and audience of the server's token with the federated identity credential on the app registration. All three must match exactly. The audience is always `api://AzureADTokenExchange`.

| Where the server runs | `CREDENTIAL_MODE` | Options for `setup-entra.sh` |
| --- | --- | --- |
| Your machine | `gcloud`, plus `GCP_SERVICE_ACCOUNT` | `--gcp-service-account SA_EMAIL` |
| Cloud Run, GCE, GKE | `gcp` | `--gcp-service-account SA_EMAIL` |
| Your machine, without Google Cloud | `client_secret`, plus `ENTRA_CLIENT_SECRET` | None. Add a secret to the app in the Entra admin center. This is not federation. |
| Azure | `managed_identity`, plus `MANAGED_IDENTITY_CLIENT_ID` | `--issuer https://login.microsoftonline.com/TENANT_ID/v2.0 --subject PRINCIPAL_ID` |
| Kubernetes and others | `token_file`, plus `FEDERATED_TOKEN_FILE` | `--issuer` and `--subject` from the token's `iss` and `sub` |

The first two rows use the same service account, so Entra sees the same identity from both.

Azure managed identities must be user-assigned and in the same tenant as the app registration.

## Deploy to Cloud Run

You need this only when other people or services must reach the server. The code and the Entra setup stay the same. Only `CREDENTIAL_MODE` and `PUBLIC_URL` change. `PUBLIC_URL` is the address that clients use, and Cloud Run's address is predictable, so you can set it on the first deployment.

```bash
gcloud run deploy entra-mcp --source . --region REGION --service-account SA_EMAIL --no-invoker-iam-check --set-env-vars "CREDENTIAL_MODE=gcp,ENTRA_TENANT_ID=TENANT_ID,ENTRA_CLIENT_ID=SERVER_APP_ID,PUBLIC_URL=https://entra-mcp-PROJECT_NUMBER.REGION.run.app/mcp"
```

`--no-invoker-iam-check` lets requests through without a Google token, because the `Authorization` header carries the Entra token. The server rejects anything without a valid one.

`--no-invoker-iam-check` needs Cloud Run Admin or Owner. With only Editor, use `--no-allow-unauthenticated` instead. Every caller then also needs a Google login in the `X-Serverless-Authorization` header, and the Entra token stays in `Authorization`. The chat page adds the Google login when `CLOUD_RUN_PRIVATE=true`.

For more settings, such as the five SAP settings, put them in a YAML file outside the project folder and pass `--env-vars-file FILE` instead of `--set-env-vars`. `.gcloudignore` keeps your `.env` files, the tests and the examples out of the upload.

To check the deployment, run the sample client with `--url` and the Cloud Run address.

### Let MCP clients sign in by themselves

Entra has no dynamic client registration, so give each client its own app registration with permission for `mcp.access` and that client's redirect URI. `setup-entra.sh` does this for the test client only.

Two settings depend on the client:

- `APP_ID_URI`. For clients that send the `resource` parameter, map a custom domain to the service, because you cannot verify `run.app` in your tenant. Then set the app's Application ID URI, `APP_ID_URI` and `PUBLIC_URL` to the same address, such as `https://mcp.example.com/mcp`.
- `ADVERTISE_OAUTH21`. Entra's v2.0 discovery document does not mention PKCE, and some clients refuse to continue without it. Setting this to `true` sends clients to Entra's OAuth 2.1 endpoint, which does. That endpoint also accepts clients that have no registration and identify themselves with a Client ID Metadata Document. Microsoft has that feature in preview and advises against it in production.

## Accept services as well as users

By default a caller must be a signed-in user. To let a service call with its own identity:

1. On the server's app registration, create an app role `Mcp.Access` with allowed member type Applications.
2. Assign the role to the service's app and grant admin consent.
3. Set `REQUIRED_APP_ROLE=Mcp.Access`.

`whoami` works for services. `my_profile` refuses them, because there is no user to act for.

## Troubleshooting

| Symptom | Cause |
| --- | --- |
| 401, and the log says the issuer or audience is wrong | The app registration issues v1.0 tokens. Set `requestedAccessTokenVersion` to `2` in its manifest. Or the client asked for a token for another API, such as Graph. |
| 403 `insufficient_scope` | The token has no `mcp.access` scope, or the caller is a service and `REQUIRED_APP_ROLE` is not set. |
| 421 | The `Host` header does not match `PUBLIC_URL`. Check the URL, or a proxy that rewrites the header. |
| `gcloud gave no identity token` | Your gcloud login expired, or you lack the Service Account Token Creator role. A new role can take a few minutes to work. |
| `AADSTS65001` from `my_profile` | Nobody has consented to the Graph permission for the server app. |
| Entra rejects the server's own token | Run `federation_check` and compare its output with the federated credential on the app registration. |

## Limits

- It accepts one Entra tenant. `common` and `organizations` are refused at startup.
- It supports the global Azure cloud only, not Azure Government or Azure China.
- The cache of exchanged tokens is in memory, so each replica has its own.
