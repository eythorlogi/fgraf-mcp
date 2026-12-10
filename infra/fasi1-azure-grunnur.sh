#!/usr/bin/env bash
# FG RAF MCP – Fasi 1: Azure grunnur
# Keyrt í Azure Cloud Shell (Bash) sem eythor@fgraf.is.
# Býr til: resource group, Log Analytics (með daglegu þaki), Container Apps umhverfi,
# storage account, Key Vault og managed identity með réttum hlutverkum.
# Engin leyndarmál eru prentuð út. Óhætt að keyra aftur (býr ekki til tvisvar).

set -euo pipefail
export AZURE_CORE_COLLECT_TELEMETRY=no

# ---------- Stillingar ----------
SUB_ID="b4f0ac4c-e509-41c1-829d-f40fa0bf00d6"   # Azure subscription 1 (FG RAF)
LOC="northeurope"
RG="rg-fgraf-mcp"
TAGS="project=fgraf-mcp owner=fgraf"
SUFFIX=$(echo -n "$SUB_ID" | sha1sum | cut -c1-5)   # fast viðskeyti svo nöfn séu einkvæm
LAW="law-fgraf-mcp"
CAE="cae-fgraf-mcp"
ST="stfgrafmcp${SUFFIX}"
KV="kv-fgraf-${SUFFIX}"
ID="id-fgraf-mcp"

say(){ printf '\n\033[1;33m▶ %s\033[0m\n' "$*"; }
ok(){ printf '  \033[32m✓ %s\033[0m\n' "$*"; }
# Ný áskrift: Azure er stundum nokkrar mínútur að "vakna" eftir skráningu providers.
# retry reynir skipun allt að 8 sinnum með 30 sek. bili.
retry(){ local n; for n in 1 2 3 4 5 6 7 8; do
  if "$@"; then return 0; fi
  printf '  … Azure ekki tilbúið, reyni aftur eftir 30 sek. (%s/8)\n' "$n" >&2; sleep 30
done; return 1; }

# ---------- 0. Rétt áskrift ----------
say "Vel áskrift"
az account set --subscription "$SUB_ID"
az account show --query "{askrift:name, tenant:tenantId, notandi:user.name}" -o table
ME=$(az ad signed-in-user show --query id -o tsv)
ok "Innskráður notandi fundinn"

# ---------- 1. Resource providers (ný áskrift þarf að skrá þá) ----------
say "Skrái resource providers (getur tekið 1–3 mín.)"
for ns in Microsoft.App Microsoft.OperationalInsights Microsoft.KeyVault Microsoft.Storage Microsoft.ManagedIdentity; do
  az provider register --namespace "$ns" --wait -o none
  ok "$ns"
done

# ---------- 2. Resource group ----------
say "Resource group $RG ($LOC)"
az group create -n "$RG" -l "$LOC" --tags $TAGS -o none
ok "$RG"

# ---------- 3. Log Analytics með daglegu þaki ----------
say "Log Analytics $LAW (þak 0,1 GB/dag, 30 daga geymsla)"
if az monitor log-analytics workspace show -g "$RG" -n "$LAW" -o none 2>/dev/null; then
  ok "$LAW er þegar til"
else
  retry az monitor log-analytics workspace create -g "$RG" -n "$LAW" -l "$LOC" \
    --retention-time 30 --quota 0.1 --tags $TAGS -o none
fi
LAW_CUSTOMER_ID=$(retry az monitor log-analytics workspace show -g "$RG" -n "$LAW" --query customerId -o tsv)
ok "$LAW"

# ---------- 4. Container Apps umhverfi ----------
say "Container Apps umhverfi $CAE (tekur 2–5 mín.)"
if az containerapp env show -g "$RG" -n "$CAE" -o none 2>/dev/null; then
  ok "$CAE er þegar til"
else
  LAW_KEY=$(az monitor log-analytics workspace get-shared-keys -g "$RG" -n "$LAW" --query primarySharedKey -o tsv)
  retry az containerapp env create -g "$RG" -n "$CAE" -l "$LOC" \
    --logs-destination log-analytics \
    --logs-workspace-id "$LAW_CUSTOMER_ID" \
    --logs-workspace-key "$LAW_KEY" \
    --tags $TAGS -o none
  unset LAW_KEY
  ok "$CAE"
fi

# ---------- 5. Storage account (audit-log, drög, innskráningarstaða) ----------
say "Storage account $ST (aðeins Entra-auðkenning, engir lyklar)"
retry az storage account create -g "$RG" -n "$ST" -l "$LOC" \
  --sku Standard_LRS --kind StorageV2 \
  --min-tls-version TLS1_2 \
  --allow-blob-public-access false \
  --allow-shared-key-access false \
  --tags $TAGS -o none
ST_ID=$(az storage account show -g "$RG" -n "$ST" --query id -o tsv)
ok "$ST"

# ---------- 6. Key Vault (RBAC) ----------
say "Key Vault $KV"
if az keyvault show -g "$RG" -n "$KV" -o none 2>/dev/null; then
  ok "$KV er þegar til"
else
  retry az keyvault create -g "$RG" -n "$KV" -l "$LOC" \
    --enable-rbac-authorization true \
    --retention-days 90 \
    --tags $TAGS -o none
  ok "$KV"
fi
KV_ID=$(az keyvault show -g "$RG" -n "$KV" --query id -o tsv)
KV_URI=$(az keyvault show -g "$RG" -n "$KV" --query properties.vaultUri -o tsv)

# ---------- 7. Managed identity fyrir þjóninn ----------
say "Managed identity $ID"
retry az identity create -g "$RG" -n "$ID" -l "$LOC" --tags $TAGS -o none
ID_PRINCIPAL=$(az identity show -g "$RG" -n "$ID" --query principalId -o tsv)
ID_CLIENT=$(az identity show -g "$RG" -n "$ID" --query clientId -o tsv)
ID_RES=$(az identity show -g "$RG" -n "$ID" --query id -o tsv)
ok "$ID"

# ---------- 8. Hlutverk ----------
say "Úthluta hlutverkum"
# Þú (eythor@) mátt setja leyndarmál í Key Vault
retry az role assignment create --assignee-object-id "$ME" --assignee-principal-type User \
  --role "Key Vault Secrets Officer" --scope "$KV_ID" -o none
ok "Þú: Key Vault Secrets Officer"
# Þjónninn má lesa leyndarmál (ekki breyta)
retry az role assignment create --assignee-object-id "$ID_PRINCIPAL" --assignee-principal-type ServicePrincipal \
  --role "Key Vault Secrets User" --scope "$KV_ID" -o none
ok "Þjónn: Key Vault Secrets User"
# Þjónninn má lesa/skrifa töflur (audit-log, drög)
retry az role assignment create --assignee-object-id "$ID_PRINCIPAL" --assignee-principal-type ServicePrincipal \
  --role "Storage Table Data Contributor" --scope "$ST_ID" -o none
ok "Þjónn: Storage Table Data Contributor"

# ---------- Samantekt (engin leyndarmál) ----------
say "Lokið. Afritaðu ALLT hér fyrir neðan og sendu Claude:"
cat <<EOF
----- FG RAF fasi 1 -----
subscription      = $SUB_ID
tenant            = $(az account show --query tenantId -o tsv)
location          = $LOC
resource_group    = $RG
log_analytics     = $LAW
containerapps_env = $CAE
cae_domain        = $(az containerapp env show -g "$RG" -n "$CAE" --query properties.defaultDomain -o tsv)
storage_account   = $ST
key_vault         = $KV
key_vault_uri     = $KV_URI
identity_name     = $ID
identity_clientId = $ID_CLIENT
identity_resource = $ID_RES
-------------------------
EOF
