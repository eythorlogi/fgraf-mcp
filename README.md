# FG RAF – MCP þjónn (Claude ↔ DK)

Þjónn sem leyfir Claude (í síma, vef og tölvu) að vinna með bókhaldskerfi FG RAF ehf. (DK, í gegnum dkPlus API).
Hýstur á Azure Container Apps (North Europe). Tengist sem *custom connector* í Claude á slóðinni
`https://fgraf-mcp.wonderfultree-2c67d556.northeurope.azurecontainerapps.io/mcp`.

## Staða: fasi 1 – aðeins lestur
| Tól | Hvað það gerir |
|---|---|
| `heilsa` | Athugar tenginguna við DK og hver er skráður inn |
| `opin_verk` | Listi yfir opin verk (valfrjáls leit) |
| `verk` | Eitt verk: grunnupplýsingar, færslur og reikningar |
| `vidskiptavinir` | Leit að viðskiptavinum |
| `vorur` | Vörur og verðskrá |

Engin tól skrifa í DK enn. Tímaskráning (drög → samþykki Felix) kemur í fasa 7.

## Öryggi
- **Innskráning:** Microsoft Entra (FG RAF tenant). Aðeins felix@ og eythor@ eru úthlutaðir appinu,
  og þjónninn hafnar öllum öðrum Entra object ID-um (`ALLOWED_OIDS`, fail closed).
- **Leyndarmál** (dkPlus token, Entra secret, lyklar) eru eingöngu í Azure Key Vault `kv-fgraf-a332f`,
  lesin með managed identity. Aldrei í kóða, GitHub, spjalli eða logum.
- **Allowlist í kóða** (`fgraf_mcp/dk.py`): aðeins skráðar DK-slóðir eru leyfðar; `post=true` er alltaf stöðvað.
  Hættulegar slóðir (`/general/table`, `/company/action`, `/Token`, DELETE o.fl.) eru ekki til í kóðanum.
- **Audit-log:** hvert tólakall er skráð í Azure Table `audit` (hver, hvað, hvenær, niðurstaða).
- **Deploy:** GitHub Actions skráir sig inn í Azure með OIDC (federated credential) – ekkert lykilorð geymt á GitHub.

## Uppbygging
```
fgraf_mcp/
  server.py   tól og MCP-þjónn
  dk.py       DK adapter + allowlist
  auth.py     Entra-innskráning (FastMCP AzureProvider) + aðgangslisti
  audit.py    audit-log
  secrets.py  Key Vault
  config.py   stillingar úr umhverfisbreytum
tests/        prófanir gegn gervi-DK
infra/        Azure Cloud Shell skriftur (fasi 1 og 2)
```

## Deploy
Push á `main` → prófanir → Docker-mynd á `ghcr.io/eythorlogi/fgraf-mcp` → Container App uppfærður → heilsuprófun.
Repo-breyta `AZURE_DEPLOY_CLIENT_ID` (clientId á `id-fgraf-deploy`) þarf að vera stillt.
Pakkinn á ghcr.io þarf að vera **public** svo Azure geti sótt myndina (hann inniheldur engin leyndarmál).
