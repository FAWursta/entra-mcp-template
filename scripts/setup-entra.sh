#!/usr/bin/env bash
# Creates the Entra side of this template with the Azure CLI:
#   1. an app registration for the MCP server, with the mcp.access scope
#   2. an app registration for a test client that may request that scope
#   3. a federated identity credential on the server app, if you name a workload
# Run `az login` first. You need permission to register applications.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: scripts/setup-entra.sh [options]
  --name NAME                    display name of the server app (default: entra-mcp)
  --app-id-uri URI               default: api://<app id>. Use the server's https URL if MCP
                                 clients send the OAuth `resource` parameter. Its domain must
                                 be verified in your tenant.
  --gcp-service-account EMAIL    trust this Google service account (needs gcloud).
                                 Works for a laptop and for Cloud Run.
  --issuer URL --subject ID      trust any other OIDC issuer, or an Azure managed identity
  --grant-consent                consent to Graph User.Read for every user in the tenant.
                                 Needs an admin. Without it my_profile fails until someone
                                 consents.
USAGE
}

die() { echo "error: $*" >&2; exit 1; }

name=entra-mcp app_id_uri='' gcp_sa='' issuer='' subject='' grant_consent=false
while (($#)); do
  case $1 in
    --name | --app-id-uri | --gcp-service-account | --issuer | --subject)
      [[ -n ${2:-} ]] || die "$1 needs a value"
      case $1 in
        --name) name=$2 ;;
        --app-id-uri) app_id_uri=$2 ;;
        --gcp-service-account) gcp_sa=$2 ;;
        --issuer) issuer=$2 ;;
        --subject) subject=$2 ;;
      esac
      shift 2 ;;
    --grant-consent) grant_consent=true; shift ;;
    -h | --help) usage; exit 0 ;;
    *) usage >&2; die "unknown option $1" ;;
  esac
done

command -v az >/dev/null || die "install the Azure CLI first: https://aka.ms/azure-cli"
tenant=$(az account show --query tenantId -o tsv) || die "run 'az login' first"

if [[ -n $gcp_sa ]]; then
  [[ -z $issuer$subject ]] || die "use --gcp-service-account or --issuer/--subject, not both"
  issuer=https://accounts.google.com
  # Entra matches the numeric unique ID in the token's sub claim, not the email address.
  subject=$(gcloud iam service-accounts describe "$gcp_sa" --format='value(uniqueId)')
fi
[[ -n $issuer && -n $subject || -z $issuer$subject ]] || die "--issuer and --subject go together"

# Display names are not unique in Entra, so a second run would create duplicates.
for app_name in "$name" "$name-client"; do
  found=$(az ad app list --display-name "$app_name" \
    --query "[?displayName=='$app_name'].appId | [0]" -o tsv)
  [[ -z $found ]] || die "an app named $app_name already exists ($found). Pass another --name."
done

# A new app takes a few seconds to reach every Entra replica.
retry() {
  local attempt
  for attempt in 1 2 3 4 5; do
    "$@" && return 0
    echo "  not ready, retrying ($attempt/5)" >&2
    sleep "${RETRY_DELAY:-5}"
  done
  die "failed: $1 $2 $3"
}

patch_app() { # app_id json
  retry az rest --method PATCH --headers Content-Type=application/json --output none \
    --url "https://graph.microsoft.com/v1.0/applications(appId='$1')" --body "$2"
}

graph_app=00000003-0000-0000-c000-000000000000
user_read=e1fe6dd8-ba31-4d61-89e7-88639da4683d
scope_id=$(uuidgen | tr '[:upper:]' '[:lower:]')

echo "Creating $name in tenant $tenant" >&2
server_app=$(az ad app create --display-name "$name" --sign-in-audience AzureADMyOrg \
  --query appId -o tsv)
app_id_uri=${app_id_uri:-api://$server_app}
patch_app "$server_app" '{
  "identifierUris": ["'"$app_id_uri"'"],
  "api": {
    "requestedAccessTokenVersion": 2,
    "oauth2PermissionScopes": [{
      "id": "'"$scope_id"'", "value": "mcp.access", "type": "User", "isEnabled": true,
      "adminConsentDisplayName": "Use the MCP server",
      "adminConsentDescription": "Lets the app call the MCP server as the signed-in user.",
      "userConsentDisplayName": "Use the MCP server",
      "userConsentDescription": "Lets the app call the MCP server as you."
    }]
  },
  "requiredResourceAccess": [{
    "resourceAppId": "'"$graph_app"'",
    "resourceAccess": [{"id": "'"$user_read"'", "type": "Scope"}]
  }]
}'
retry az ad sp create --id "$server_app" --output none

echo "Creating $name-client" >&2
client_app=$(az ad app create --display-name "$name-client" --sign-in-audience AzureADMyOrg \
  --public-client-redirect-uris http://localhost --query appId -o tsv)
patch_app "$client_app" '{
  "requiredResourceAccess": [{
    "resourceAppId": "'"$server_app"'",
    "resourceAccess": [{"id": "'"$scope_id"'", "type": "Scope"}]
  }]
}'
retry az ad sp create --id "$client_app" --output none
# Users of a pre-authorized client see no consent prompt for mcp.access.
patch_app "$server_app" '{
  "api": {"preAuthorizedApplications": [
    {"appId": "'"$client_app"'", "delegatedPermissionIds": ["'"$scope_id"'"]}
  ]}
}'

if [[ -n $issuer ]]; then
  echo "Trusting $subject from $issuer" >&2
  retry az ad app federated-credential create --id "$server_app" --output none --parameters '{
    "name": "mcp-server-workload", "issuer": "'"$issuer"'", "subject": "'"$subject"'",
    "audiences": ["api://AzureADTokenExchange"]
  }'
fi

if $grant_consent; then
  echo "Granting User.Read for all users" >&2
  retry az ad app permission grant --id "$server_app" --api "$graph_app" --scope User.Read \
    --output none
fi

echo "Done. Put these lines in .env:" >&2
echo "ENTRA_TENANT_ID=$tenant"
echo "ENTRA_CLIENT_ID=$server_app"
echo "APP_ID_URI=$app_id_uri"
if [[ -n $gcp_sa ]]; then
  echo "CREDENTIAL_MODE=gcloud"
  echo "GCP_SERVICE_ACCOUNT=$gcp_sa"
fi
echo "# Test client: uv run scripts/client.py --client-id $client_app"
