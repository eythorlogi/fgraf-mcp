"""Ræsir þjóninn: `python -m fgraf_mcp`.

Á Azure: innskráning með Entra, leyndarmál úr Key Vault, audit-log í Table Storage.
Á eigin vél (FGRAF_LOCAL_DEV=1): engin innskráning, token úr umhverfisbreytunni DKPLUS_TOKEN
(sett í .env sem fer aldrei á GitHub).
"""

from __future__ import annotations

import logging
import os

import uvicorn

from .audit import Audit, MemorySink, TableSink
from .auth import build_auth
from .config import Settings
from .dk import DkClient
from .secrets import Secrets
from .server import create_app


def build():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings.from_env()
    secrets = Secrets(settings)
    dk = DkClient(lambda: secrets.get("dkplus-token"), base_url=settings.dkplus_base_url)

    if settings.local_dev:
        logging.getLogger("fgraf").warning("ÞRÓUNARHAMUR: engin innskráning. Aldrei nota á netinu.")
        return create_app(settings, dk, Audit(MemorySink()), auth=None)

    missing = [n for n, v in {
        "BASE_URL": settings.base_url, "KEY_VAULT_URI": settings.key_vault_uri,
        "STORAGE_ACCOUNT": settings.storage_account, "ENTRA_TENANT_ID": settings.entra_tenant_id,
        "ENTRA_CLIENT_ID": settings.entra_client_id, "ALLOWED_OIDS": ",".join(settings.allowed_oids),
    }.items() if not v]
    if missing:
        raise SystemExit(f"Stillingar vantar: {', '.join(missing)}")

    from azure.identity.aio import ManagedIdentityCredential

    credential = ManagedIdentityCredential(client_id=settings.managed_identity_client_id or None)
    auth = build_auth(settings, secrets, credential)
    audit = Audit(TableSink(settings.storage_account, credential))
    return create_app(settings, dk, audit, auth=auth)


def main() -> None:
    port = int(os.getenv("PORT", "8000"))
    host = "127.0.0.1" if os.getenv("FGRAF_LOCAL_DEV") == "1" else "0.0.0.0"
    uvicorn.run(build(), host=host, port=port, proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
