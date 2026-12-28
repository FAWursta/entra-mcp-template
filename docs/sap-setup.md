# Connect the MCP server to SAP

SAP does not accept Entra's tokens. It has its own, so there are two swaps:

```
MCP server --(1) user token--> Entra ID: returns a signed proof of who the user is (SAML)
MCP server --(2) that proof + the server's SAP password--> SAP: returns an SAP token
MCP server --(3) SAP token--> SAP: returns what this user may see
```

Swap 2 works only if SAP trusts Entra. That takes an app in Entra that represents SAP, and a trusted provider in SAP.

You can try all of this without an SAP system. `examples/oauth-saml-server` runs on your own machine. It checks Entra's signature, the audience, the recipient and the dates, and it has two SAP accounts with made-up orders. It is not SAP, so a real system can still need settings that this guide does not cover.

## Part 1. The SAP app in Entra

You need the MCP server working first, so that `my_profile` shows your name. Sign in to the [Microsoft Entra admin center](https://entra.microsoft.com).

### 1. Add it

1. Go to **Entra ID** > **Enterprise apps** > **New application**.
2. Search for **SAP NetWeaver** and select it. Microsoft's own SAP guide uses this app.
3. Name: `oauth-saml-server`. Select **Create** and wait until the app opens.

### 2. Tell Entra about this SAP

1. Open **Single sign-on** and select **SAML**.
2. In **Basic SAML Configuration**, select **Edit** and fill in:

   | Field | OAuth SAML server | Real SAP |
   | --- | --- | --- |
   | Identifier (Entity ID) | `https://oauth-saml-server.example` | The Provider Name in transaction `SAML2` |
   | Reply URL | `http://localhost:8002/sap/bc/sec/oauth2/token` | `https://HOST:PORT/sap/bc/sec/oauth2/token`, plus `?sap-client=NNN` if SAP expects it |
   | Sign on URL | `http://localhost:8002` | Any address. SAP does not use it. |

   Delete any other Identifier or Reply URL that is already there.

3. Select **Save**. If Entra offers to test sign-in, choose not to. Nobody signs in to this app with a browser.

Why: Entra writes both values into the proof. SAP refuses a proof that was made for another system or another address.

### 3. Check which name Entra sends

In **Attributes & Claims**, **Unique User Identifier (Name ID)** must be `user.userprincipalname`. If it has a transformation such as `ExtractMailPrefix()`, edit it: set **Source** to **Attribute** and choose `user.userprincipalname`.

Why: SAP finds its own user by this name. It must match the email address on the SAP account. If this is not set, Entra sends a long random ID that SAP can't match to anyone. An app that was created with a script starts without it.

A guest account has a longer name in Entra, such as `pat_example.com#EXT#@TENANT.onmicrosoft.com`. Put that name on the SAP account, or choose `user.mail` here if every user has an email address in Entra.

### 4. Copy the trust address

In **SAML Certificates**, copy **App Federation Metadata Url**. For a real SAP, download **Federation Metadata XML** and give the file to the SAP admin.

Why: it holds the certificate that Entra signs with. This is how SAP comes to trust Entra. The certificate expires after a few years, and SAP then needs the new one.

### 5. Choose who may use it

Open **Users and groups** > **Add user/group** and add the people who may reach SAP.

To see both ways a person can be refused, add someone who has no SAP account. Entra lets them through and SAP refuses them. Someone you don't add here is refused by Entra, as long as **Assignment required** is on under **Properties**.

### 6. Let the MCP server ask for the proof

This step is on the MCP server's app, not on `oauth-saml-server`.

1. Go to **App registrations** > **All applications** > `entra-mcp` > **API permissions** > **Add a permission**.
2. On the tab **APIs my organization uses**, search for `oauth-saml-server` and select it.
3. Select **Delegated permissions**, tick `user_impersonation`, and select **Add permissions**.
4. Select **Grant admin consent for** your tenant, then confirm.

Why: without it, Entra refuses the first swap with `AADSTS65001`.

## Part 2. The SAP side

### With the OAuth SAML server

1. Copy `examples/oauth-saml-server/.env.example` to `examples/oauth-saml-server/.env`. Paste the address from step 4 and enter the sign-in names of your test users.

2. Start it and leave it running:

   ```bash
   uv run examples/oauth-saml-server/oauth_saml_server.py
   ```

#### On Cloud Run

Do this when the MCP server runs on Cloud Run too. There are two ways, and your Google Cloud role decides which one you can use.

- **Next to the MCP server**, as a second container in its Cloud Run service. Anyone who can deploy to Cloud Run can do this. The MCP server reaches it on `localhost:8002`, so Entra needs no change.
- **As its own Cloud Run service.** This is closer to a real SAP system, which has its own address. It needs Cloud Run Admin or Owner, because only those roles can let the MCP server call another private service.

##### Next to the MCP server

1. Put its settings in a file outside the project folder, such as `~/oauth-saml-server.yaml`. Use the values from its `.env`:

   ```yaml
   ENTRA_METADATA_URL: "the address from step 4"
   SAP_CLIENT_PASSWORD: "test-only"
   SALES_EAST_EMAILS: "alice@example.com"
   SALES_WEST_EMAILS: ""
   ```

   A file is easier than `--set-env-vars`, which splits values at commas. Leave out `SAP_BASE_URL`. Its default, `http://localhost:8002`, already matches the Reply URL from step 2.

2. Put the MCP server's settings in a second file, such as `~/entra-mcp.yaml`:

   ```yaml
   CREDENTIAL_MODE: "gcp"
   ENTRA_TENANT_ID: "TENANT_ID"
   ENTRA_CLIENT_ID: "SERVER_APP_ID"
   PUBLIC_URL: "https://entra-mcp-PROJECT_NUMBER.REGION.run.app/mcp"
   SAP_BASE_URL: "http://localhost:8002"
   SAP_PROVIDER_NAME: "https://oauth-saml-server.example"
   SAP_CLIENT_ID: "MCP_CLIENT"
   SAP_CLIENT_PASSWORD: "test-only"
   SAP_SCOPE: "API_SALES_ORDER_SRV_0001"
   ```

3. Build the OAuth SAML server's image. `gcloud` builds only one container from source per deploy, so this one comes first. `cloud-run-source-deploy` is the folder that `gcloud run deploy --source` makes in Artifact Registry. If you have never deployed from source in this project, make it first with `gcloud artifacts repositories create cloud-run-source-deploy --repository-format docker --location REGION`.

   ```bash
   gcloud builds submit examples/oauth-saml-server --tag REGION-docker.pkg.dev/PROJECT_ID/cloud-run-source-deploy/oauth-saml-server
   ```

4. Deploy both containers from the project folder:

   ```bash
   gcloud run deploy entra-mcp --region REGION --service-account SA_EMAIL --no-allow-unauthenticated \
     --container entra-mcp --source . --port 8080 --env-vars-file ~/entra-mcp.yaml --depends-on oauth-saml-server \
     --container oauth-saml-server --image REGION-docker.pkg.dev/PROJECT_ID/cloud-run-source-deploy/oauth-saml-server \
     --env-vars-file ~/oauth-saml-server.yaml --startup-probe tcpSocket.port=8002,periodSeconds=2,failureThreshold=30
   ```

   `--depends-on` starts the MCP server only after the OAuth SAML server answers on port 8002. Callers from outside reach only port 8080, the MCP server.

   `--no-allow-unauthenticated` keeps the service private, which needs no extra role. Every caller then also needs a Google login. The chat page adds one when `CLOUD_RUN_PRIVATE=true`, as [its README](../examples/adk/README.md) explains. With Cloud Run Admin or Owner, you can use `--no-invoker-iam-check` instead, as in the [reference](reference.md).

5. Both logs are under **Cloud Run** > `entra-mcp` > **Logs**. Each line names its container.

##### As its own service

This needs Cloud Run Admin or Owner. Cloud Run addresses look like `https://SERVICE-PROJECT_NUMBER.REGION.run.app`, so you know the address before you deploy.

1. In Entra, change the Reply URL from step 2 to `https://oauth-saml-server-PROJECT_NUMBER.REGION.run.app/sap/bc/sec/oauth2/token`. Entra puts only the first Reply URL in the proof, so the copy on your machine stops working until you change it back.

2. Put the settings in a file outside the project folder, such as `~/oauth-saml-server.yaml`. Use the values from your `.env`, and add the server's own address:

   ```yaml
   ENTRA_METADATA_URL: "the address from step 4"
   SAP_CLIENT_PASSWORD: "test-only"
   SALES_EAST_EMAILS: "alice@example.com"
   SALES_WEST_EMAILS: ""
   SAP_BASE_URL: "https://oauth-saml-server-PROJECT_NUMBER.REGION.run.app"
   ```

   A file is easier than `--set-env-vars`, which splits values at commas.

3. Deploy it from the project folder:

   ```bash
   gcloud run deploy oauth-saml-server --source examples/oauth-saml-server --region REGION --no-invoker-iam-check --env-vars-file ~/oauth-saml-server.yaml
   ```

   `--no-invoker-iam-check` lets the MCP server in without a Google token. The server checks Entra's signature and the MCP server's password itself. Its `.env` file is not uploaded.

4. Its log is under **Cloud Run** > `oauth-saml-server` > **Logs**. It shows the same checks as the terminal.

### With a real SAP system

The SAP admin does this. It follows [Microsoft's guide](https://learn.microsoft.com/en-us/power-platform/sap/connect/entra-id-apim-oauth), steps 3 to 5.

| Transaction | What to set |
| --- | --- |
| `SAML2` | Under **Trusted Providers**, choose the **OAuth 2.0 Identity Providers** list and add Entra from the metadata file. Set the supported NameID format to **Email**. |
| `SU01` | A technical user of type **System** for the MCP server. Its name and password become `SAP_CLIENT_ID` and `SAP_CLIENT_PASSWORD`. |
| `SU01` | The right email address on every person's own SAP account. |
| `SOAUTH2` | An OAuth client for the technical user, with Entra as the trusted provider and the OData service as its scope. |

## Part 3. The MCP server

Put the five SAP settings in `.env`. `.env.example` has the values for the OAuth SAML server. Then restart the server.

```
SAP_BASE_URL=http://localhost:8002
SAP_PROVIDER_NAME=https://oauth-saml-server.example
SAP_CLIENT_ID=MCP_CLIENT
SAP_CLIENT_PASSWORD=test-only
SAP_SCOPE=API_SALES_ORDER_SRV_0001
```

On Cloud Run, set `SAP_BASE_URL` to `http://localhost:8002` when the OAuth SAML server runs next to the MCP server, or to its Cloud Run address when it runs as its own service. Keep a real `SAP_CLIENT_PASSWORD` in Secret Manager and not in a plain setting. Unlike Entra, SAP still needs a password from the server.

Now call `sap_sales_orders`, from the chat page or with the sample client. To see what happened, look at both terminals. The MCP server prints one line for each step, and the OAuth SAML server prints every check it makes. Neither prints a token.

## If it fails

| What you see | What to do |
| --- | --- |
| Entra won't save the Reply URL because it isn't `https` | Enter `https://localhost:8002/sap/bc/sec/oauth2/token` there, and set `SAP_BASE_URL=https://localhost:8002` in `examples/oauth-saml-server/.env` only. |
| `AADSTS65001` | Step 6 is missing, or nobody granted admin consent. |
| `AADSTS50105` | The person is not in **Users and groups**. See step 5. |
| `AADSTS500011` | `SAP_PROVIDER_NAME` is not the Identifier from step 2. |
| SAP did not accept this user, and its log says `No user found with` a sign-in name | That person has no SAP account with this name. Put the name on an SAP account. |
| The same, but with a long random ID in place of a name | The Name ID is not set. See step 3. |
| The log says `Recipient` is invalid | The Reply URL from step 2 is not SAP's token address. Entra uses the first one in the list. |
| The log says the assertion isn't signed by the trusted identity provider | SAP has an old certificate. Copy the address from step 4 again and restart the OAuth SAML server. |
| Could not reach SAP | The OAuth SAML server is not running, or `SAP_BASE_URL` is wrong. |
| On Cloud Run, `STARTUP TCP probe failed` for `oauth-saml-server` | It must listen on all addresses, because Cloud Run checks it from outside the container. Its Dockerfile sets `HOST=0.0.0.0`, so don't set `HOST` in its settings. |
| Calls to the OAuth SAML server's own Cloud Run service get `403` | That service checks for a Google login. Run it next to the MCP server instead, or ask an admin to deploy it with `--no-invoker-iam-check`. |
