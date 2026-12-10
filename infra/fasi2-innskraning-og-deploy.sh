#!/usr/bin/env bash
# FG RAF MCP – Fasi 2: innskráning (Entra) + tómur Container App + deploy-auðkenni fyrir GitHub
# Keyrt í Azure Cloud Shell (Bash) sem eythor@fgraf.is, á eftir fasa 1.
# Engin leyndarmál eru prentuð út: þau fara beint í Key Vault. Óhætt að keyra aftur.

set -euo pipefail
export AZURE_CORE_COLLECT_TELEMETRY=no

# ---------- Úr fasa 1 ----------
SUB_ID="b4f0ac4c-e509-41c1-829d-f40fa0bf00d6"
TENANT_ID="7df2933c-b1d9-4da2-a24c-081c597c2e7a"
LOC="northeurope"
RG="rg-fgraf-mcp"
CAE="cae-fgraf-mcp"
ST="stfgrafmcpa332f"
KV="kv-fgraf-a332f"
KV_URI="https://kv-fgraf-a332f.vault.azure.net/"
ID="id-fgraf-mcp"
TAGS="project=fgraf-mcp owner=fgraf"

# ---------- Nýtt í fasa 2 ----------
APP_NAME="fgraf-mcp"                       # Container App (þjónninn)
ENTRA_APP="FG RAF - Claude tenging"        # Innskráningar-app í Entra
SCOPE="fgraf.use"
USERS=("felix@fgraf.is" "eythor@fgraf.is") # Einu notendurnir sem mega tengjast
DEPLOY_ID="id-fgraf-deploy"                # Auðkenni sem GitHub Actions notar til að deploya
GITHUB_REPO="eythorlogi/fgraf-mcp"         # Einka-repo sem þú býrð til á GitHub
# GitHub setur nú föst auðkenni í OIDC subject: eigandi@id/repo@id
GITHUB_SUBJECT="repo:eythorlogi@24485370/fgraf-mcp@1491290797:ref:refs/heads/main"

say(){ printf '\n\033[1;33m▶ %s\033[0m\n' "$*"; }
ok(){ printf '  \033[32m✓ %s\033[0m\n' "$*"; }
warn(){ printf '  \033[31m! %s\033[0m\n' "$*"; }
retry(){ local n; for n in 1 2 3 4 5 6 7 8; do
  if "$@"; then return 0; fi
  printf '  … ekki tilbúið, reyni aftur eftir 30 sek. (%s/8)\n' "$n" >&2; sleep 30
done; return 1; }
GRAPH="https://graph.microsoft.com/v1.0"
TODO=()

az account set --subscription "$SUB_ID"
[ "$(az account show --query tenantId -o tsv)" = "$TENANT_ID" ] || { warn "Rangur tenant"; exit 1; }

# ---------- 1. Container App (tómur í bili, fær fasta slóð) ----------
say "Container App $APP_NAME (tóm prufumynd í bili; GitHub setur inn réttan kóða síðar)"
ID_RES=$(az identity show -g "$RG" -n "$ID" --query id -o tsv)
ID_CLIENT=$(az identity show -g "$RG" -n "$ID" --query clientId -o tsv)
if az containerapp show -g "$RG" -n "$APP_NAME" -o none 2>/dev/null; then
  ok "$APP_NAME er þegar til"
else
  retry az containerapp create -g "$RG" -n "$APP_NAME" --environment "$CAE" \
    --image mcr.microsoft.com/k8se/quickstart:latest \
    --target-port 80 --ingress external \
    --cpu 0.25 --memory 0.5Gi --min-replicas 0 --max-replicas 1 \
    --user-assigned "$ID_RES" --tags $TAGS -o none
  ok "$APP_NAME"
fi
FQDN=$(az containerapp show -g "$RG" -n "$APP_NAME" --query properties.configuration.ingress.fqdn -o tsv)
BASE_URL="https://${FQDN}"
REDIRECT="${BASE_URL}/auth/callback"
ok "Slóð: $BASE_URL"

# ---------- 2. Entra app (innskráning) ----------
say "Entra app: $ENTRA_APP"
APP_ID=$(az ad app list --display-name "$ENTRA_APP" --query "[0].appId" -o tsv)
if [ -z "$APP_ID" ]; then
  APP_ID=$(az ad app create --display-name "$ENTRA_APP" \
    --sign-in-audience AzureADMyOrg \
    --web-redirect-uris "$REDIRECT" \
    --query appId -o tsv)
  ok "Búið til"
else
  az ad app update --id "$APP_ID" --web-redirect-uris "$REDIRECT"
  ok "Var til; redirect uppfært"
fi
APP_OBJ=$(az ad app show --id "$APP_ID" --query id -o tsv)

# Expose an API: api://<client-id> + scope fgraf.use + access token v2 (krafa FastMCP)
retry az ad app update --id "$APP_ID" --identifier-uris "api://${APP_ID}"
SCOPE_ID=$(az ad app show --id "$APP_ID" --query "api.oauth2PermissionScopes[?value=='${SCOPE}'].id | [0]" -o tsv)
[ -n "$SCOPE_ID" ] || SCOPE_ID=$(cat /proc/sys/kernel/random/uuid)
retry az rest --method PATCH --uri "${GRAPH}/applications/${APP_OBJ}" \
  --headers "Content-Type=application/json" \
  --body "{\"api\":{\"requestedAccessTokenVersion\":2,\"oauth2PermissionScopes\":[{
    \"id\":\"${SCOPE_ID}\",\"value\":\"${SCOPE}\",\"type\":\"User\",\"isEnabled\":true,
    \"adminConsentDisplayName\":\"Nota FG RAF tenginguna\",
    \"adminConsentDescription\":\"Leyfir Claude að nota FG RAF MCP þjóninn fyrir hönd notandans.\",
    \"userConsentDisplayName\":\"Nota FG RAF tenginguna\",
    \"userConsentDescription\":\"Leyfir Claude að nota FG RAF MCP þjóninn fyrir þína hönd.\"}]}}"
ok "API: api://${APP_ID}/${SCOPE} (access token v2)"

# Heimildir: Microsoft Graph openid/profile/email/offline_access/User.Read + eigið scope
cat > /tmp/rra.json <<EOF
[
 {"resourceAppId":"00000003-0000-0000-c000-000000000000","resourceAccess":[
   {"id":"37f7f235-527c-4136-accd-4a02d197296e","type":"Scope"},
   {"id":"14dad69e-099b-42c9-810b-d002981feec1","type":"Scope"},
   {"id":"64a6cdd6-aab1-4aaf-94b8-3cc8405e90d0","type":"Scope"},
   {"id":"7427e0e9-2fba-42fe-b0c0-848c9e6a8182","type":"Scope"},
   {"id":"e1fe6dd8-ba31-4d61-89e7-88639da4683d","type":"Scope"}]},
 {"resourceAppId":"${APP_ID}","resourceAccess":[{"id":"${SCOPE_ID}","type":"Scope"}]}
]
EOF
retry az ad app update --id "$APP_ID" --required-resource-accesses @/tmp/rra.json
rm -f /tmp/rra.json
ok "Heimildir skráðar"

# ---------- 3. Service principal: aðeins úthlutaðir notendur ----------
say "Aðgangur: aðeins ${USERS[*]}"
SP_OBJ=$(az ad sp show --id "$APP_ID" --query id -o tsv 2>/dev/null || true)
if [ -z "$SP_OBJ" ]; then
  SP_OBJ=$(retry az ad sp create --id "$APP_ID" --query id -o tsv)
fi
if az ad sp update --id "$SP_OBJ" --set appRoleAssignmentRequired=true 2>/dev/null; then
  ok "Assignment required = Já"
else
  warn "Gat ekki krafist úthlutunar (vantar stjórnendahlutverk)"
  TODO+=("Felix: Entra → Enterprise applications → '$ENTRA_APP' → Properties → Assignment required = Yes → Save")
fi
ALLOWED_OIDS=()
for u in "${USERS[@]}"; do
  OID=$(az ad user show --id "$u" --query id -o tsv 2>/dev/null || true)
  if [ -z "$OID" ]; then warn "Notandi $u fannst ekki"; TODO+=("Athuga notandanafn $u"); continue; fi
  ALLOWED_OIDS+=("$OID")
  if az rest --method GET --uri "${GRAPH}/servicePrincipals/${SP_OBJ}/appRoleAssignedTo" \
       --query "value[?principalId=='${OID}'] | length(@)" -o tsv 2>/dev/null | grep -q '^[1-9]'; then
    ok "$u þegar úthlutað"
  elif az rest --method POST --uri "${GRAPH}/servicePrincipals/${SP_OBJ}/appRoleAssignedTo" \
       --headers "Content-Type=application/json" \
       --body "{\"principalId\":\"${OID}\",\"resourceId\":\"${SP_OBJ}\",\"appRoleId\":\"00000000-0000-0000-0000-000000000000\"}" \
       -o none 2>/dev/null; then
    ok "$u úthlutað"
  else
    warn "Gat ekki úthlutað $u"
    TODO+=("Felix: Entra → Enterprise applications → '$ENTRA_APP' → Users and groups → Add → $u")
  fi
done

# ---------- 4. Admin consent ----------
say "Admin consent"
if az ad app permission admin-consent --id "$APP_ID" 2>/dev/null; then
  ok "Samþykkt fyrir FG RAF"
else
  warn "Þarf Global Admin (Felix)"
  TODO+=("Felix: Entra → App registrations → '$ENTRA_APP' → API permissions → 'Grant admin consent for FG RAF' → Yes")
fi

# ---------- 5. Leyndarmál beint í Key Vault (aldrei prentuð) ----------
say "Leyndarmál í Key Vault $KV"
has_secret(){ az keyvault secret show --vault-name "$KV" -n "$1" -o none 2>/dev/null; }
kv_set(){ az keyvault secret set --vault-name "$KV" -n "$1" --file <(printf '%s' "$2") -o none; }
put_secret(){ # $1 = nafn; gildið kemur á stdin (fer aldrei á skjá né í skipanalínu az)
  local v; v=$(cat)
  [ -n "$v" ] || { warn "Tómt gildi fyrir $1, hætti"; exit 1; }
  retry kv_set "$1" "$v"; }
if has_secret entra-client-secret; then ok "entra-client-secret er þegar til"; else
  az ad app credential reset --id "$APP_ID" --append --display-name "fgraf-mcp" --years 2 \
    --query password -o tsv 2>/dev/null | tr -d '\n' | put_secret entra-client-secret
  ok "entra-client-secret (gildir í 2 ár)"
fi
if has_secret jwt-signing-key; then ok "jwt-signing-key er þegar til"; else
  openssl rand -base64 48 | tr -d '\n' | put_secret jwt-signing-key; ok "jwt-signing-key"
fi
if has_secret storage-encryption-key; then ok "storage-encryption-key er þegar til"; else
  openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n' | put_secret storage-encryption-key; ok "storage-encryption-key"
fi
if has_secret dkplus-token; then ok "dkplus-token er þegar til"; else
  TODO+=("Eyþór: nýr dkPlus token → Key Vault $KV → Secrets → Generate/Import → nafn: dkplus-token (aldrei í spjall)")
fi

# ---------- 6. Stillingar á þjóninum (engin leyndarmál) ----------
say "Stillingar á $APP_NAME"
OIDS_CSV=$(IFS=,; echo "${ALLOWED_OIDS[*]:-}")
retry az containerapp update -g "$RG" -n "$APP_NAME" --set-env-vars \
  "AZURE_CLIENT_ID=${ID_CLIENT}" "KEY_VAULT_URI=${KV_URI}" "STORAGE_ACCOUNT=${ST}" \
  "ENTRA_TENANT_ID=${TENANT_ID}" "ENTRA_CLIENT_ID=${APP_ID}" "ENTRA_SCOPE=${SCOPE}" \
  "BASE_URL=${BASE_URL}" "ALLOWED_OIDS=${OIDS_CSV}" -o none
ok "Umhverfisbreytur settar"

# ---------- 7. Deploy-auðkenni fyrir GitHub Actions (enginn lykill geymdur á GitHub) ----------
say "Deploy-auðkenni $DEPLOY_ID ← GitHub $GITHUB_REPO (main)"
retry az identity create -g "$RG" -n "$DEPLOY_ID" -l "$LOC" --tags $TAGS -o none
DEP_PRINCIPAL=$(az identity show -g "$RG" -n "$DEPLOY_ID" --query principalId -o tsv)
DEP_CLIENT=$(az identity show -g "$RG" -n "$DEPLOY_ID" --query clientId -o tsv)
RG_ID=$(az group show -n "$RG" --query id -o tsv)
retry az role assignment create --assignee-object-id "$DEP_PRINCIPAL" --assignee-principal-type ServicePrincipal \
  --role Contributor --scope "$RG_ID" -o none
ok "Contributor á $RG (ekki Key Vault-lestur, ekki hlutverkaúthlutun)"
if az identity federated-credential show -g "$RG" --identity-name "$DEPLOY_ID" -n github-main -o none 2>/dev/null; then
  ok "Federated credential er þegar til"
else
  retry az identity federated-credential create -g "$RG" --identity-name "$DEPLOY_ID" -n github-main \
    --issuer "https://token.actions.githubusercontent.com" \
    --subject "$GITHUB_SUBJECT" \
    --audiences "api://AzureADTokenExchange" -o none
  ok "Federated credential: $GITHUB_SUBJECT"
fi

# ---------- Samantekt ----------
say "Lokið. Afritaðu ALLT hér fyrir neðan og sendu Claude:"
cat <<EOF
----- FG RAF fasi 2 -----
base_url          = $BASE_URL
redirect_uri      = $REDIRECT
entra_app_id      = $APP_ID
entra_scope       = api://${APP_ID}/${SCOPE}
allowed_users     = ${#ALLOWED_OIDS[@]} af ${#USERS[@]}
deploy_client_id  = $DEP_CLIENT
github_repo       = $GITHUB_REPO
secrets_in_kv     = $(az keyvault secret list --vault-name "$KV" --query "[].name" -o tsv | tr '\n' ' ')
-------------------------
EOF
if [ ${#TODO[@]} -gt 0 ]; then
  say "Eftir að gera handvirkt:"
  for t in "${TODO[@]}"; do echo "  - $t"; done
fi
