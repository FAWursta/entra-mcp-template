# Set up Entra ID for the MCP server in the admin center

This does by hand what `scripts/setup-entra.sh` does. It takes two app registrations:

- The server app represents the MCP server. Users get tokens for it, and it calls Microsoft Graph for them.
- The client app represents the program that users sign in with, such as the sample client.

No password or secret is created or exchanged.

## What each side provides

| From us, to the Entra admin | Value |
| --- | --- |
| Issuer | `https://accounts.google.com` |
| Subject | The unique ID of our Google service account, a 21-digit number |
| Audience | `api://AzureADTokenExchange` |
| Redirect URI of the client app | `http://localhost` for the sample client |

| From the Entra admin, to us | Where it is |
| --- | --- |
| Directory (tenant) ID | Overview page of either app |
| Application (client) ID of the server app | Overview page of the server app |
| Application (client) ID of the client app | Overview page of the client app |

None of these values are secret.

To find the unique ID of a Google service account:

```bash
gcloud iam service-accounts describe SA_EMAIL --format='value(uniqueId)'
```

## Who can do this

Parts 1 and 2 need the Application Developer role or higher. Some tenants let every user register apps. The two "Grant admin consent" steps need a Cloud Application Administrator or higher.

## Part 1. The server app

Sign in to the [Microsoft Entra admin center](https://entra.microsoft.com). If you have more than one tenant, use the Settings icon at the top to switch to the right one.

### 1. Register it

1. Go to **Entra ID** > **App registrations** > **New registration**.
2. Name: `entra-mcp`.
3. Supported account types: **Single tenant only**.
4. Leave the redirect URI empty. Nobody signs in to the server itself.
5. Select **Register**.
6. On the **Overview** page, copy the **Application (client) ID** and the **Directory (tenant) ID**.

### 2. Switch it to version 2 tokens

1. Open **Manifest**.
2. Find `requestedAccessTokenVersion` inside `api`. It says `null`. Change it to `2`.
3. Select **Save**.

Why: `null` means version 1 tokens, which have a different issuer and audience. The server rejects them with a 401. This step is easy to miss.

### 3. Create the permission that clients ask for

1. Open **Expose an API**.
2. Next to **Application ID URI**, select **Add**. Keep the suggested `api://<client ID>` and select **Save**.
3. Select **Add a scope** and fill in:

   | Field | Value |
   | --- | --- |
   | Scope name | `mcp.access` |
   | Who can consent | Admins and users |
   | Admin consent display name | Use the MCP server |
   | Admin consent description | Lets the app call the MCP server as the signed-in user. |
   | User consent display name | Use the MCP server |
   | User consent description | Lets the app call the MCP server as you. |
   | State | Enabled |

4. Select **Add scope**.

Why: the server only accepts tokens that carry `mcp.access`. This is how a user's sign-in is limited to this server.

### 4. Let it read the signed-in user's profile

1. Open **API permissions**. Microsoft Graph `User.Read` is already listed, because the admin center adds it to every new app.
2. Select **Grant admin consent for** your tenant, then confirm.
3. Check that the Status column now says it is granted.

Why: the server calls Graph for the user, but it has no screen where the user could approve that. An admin approves it once for everyone. `User.Read` covers only the signed-in user's own profile.

### 5. Trust the Google service account

This step is the federation.

1. Open **Certificates & secrets** > **Federated credentials** > **Add credential**.
2. Federated credential scenario: **Other issuer**.
3. Fill in:

   | Field | Value |
   | --- | --- |
   | Issuer | `https://accounts.google.com` |
   | Subject identifier (the form may call it Value) | The 21-digit unique ID, not the email address |
   | Name | `google-service-account`. It cannot be changed later. |
   | Audience | Keep `api://AzureADTokenExchange` |

4. Select **Add**.

Why: the server sends Entra a short-lived token signed by Google. Entra accepts it in place of a client secret if the issuer, subject and audience match this entry exactly. Entra does not check the values when you save them. A typo shows up only when the server first connects.

## Part 2. The client app

### 6. Register it

1. Go to **App registrations** > **New registration**.
2. Name: `entra-mcp-client`. Supported account types: **Single tenant only**. Select **Register**.
3. Copy the **Application (client) ID**.

### 7. Set where sign-in returns to

1. Open **Authentication** > **Add Redirect URI** > **Mobile and desktop applications**.
2. Under custom redirect URIs, enter `http://localhost`.
3. Select **Configure**.

Why: after sign-in, Entra only sends the user back to an address listed here. The platform matters. Under **Web**, Entra would expect the client to have a secret.

### 8. Let it call the server

1. Open **API permissions** > **Add a permission** > **My APIs** > `entra-mcp`.
   **My APIs** lists only apps that you own. If `entra-mcp` is not there, use the **APIs my organization uses** tab and search for it by name.
2. Select **Delegated permissions**, tick `mcp.access`, and select **Add permissions**.
3. Select **Grant admin consent for** your tenant, then confirm.

Why: delegated means the client acts as the signed-in user. Consenting here saves each user from a prompt.

## Connect the server

Put the IDs in `.env`:

```
ENTRA_TENANT_ID=<Directory (tenant) ID>
ENTRA_CLIENT_ID=<Application (client) ID of the server app>
```

Start the server with `uv run entra-mcp`. In another terminal, run the sample client with the client app's ID:

```bash
uv run scripts/client.py --client-id CLIENT_APP_ID
```

| Result | What it proves |
| --- | --- |
| `whoami` shows your name | Steps 1, 2, 3, 6, 7 and 8 are right |
| `federation_check` shows `"entra_accepted": true` | Step 5 is right |
| `my_profile` shows your profile | Step 4 is right, and everything works together |

The server's terminal shows one line for each step: whose token it checked, when it got a new proof of its own identity, and each swap with Entra. It never prints a token.

## Undo it

Delete both app registrations. That removes the permission, the consent and the federated credential with them.
