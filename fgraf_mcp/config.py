"""Stillingar úr umhverfisbreytum. Engin leyndarmál hér: þau koma úr Key Vault."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import urlparse


def _csv(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


@dataclass(frozen=True)
class Settings:
    # Azure
    base_url: str = ""
    managed_identity_client_id: str = ""
    key_vault_uri: str = ""
    storage_account: str = ""
    # Entra (innskráning)
    entra_tenant_id: str = ""
    entra_client_id: str = ""
    entra_scope: str = "fgraf.use"
    allowed_oids: list[str] = field(default_factory=list)
    # DK
    dkplus_base_url: str = "https://api.dkplus.is/api/v1"
    # Þróun á eigin vél: engin innskráning, leyndarmál úr umhverfisbreytum
    local_dev: bool = False

    @property
    def host(self) -> str:
        return urlparse(self.base_url).netloc if self.base_url else ""

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            base_url=os.getenv("BASE_URL", "").rstrip("/"),
            managed_identity_client_id=os.getenv("AZURE_CLIENT_ID", ""),
            key_vault_uri=os.getenv("KEY_VAULT_URI", ""),
            storage_account=os.getenv("STORAGE_ACCOUNT", ""),
            entra_tenant_id=os.getenv("ENTRA_TENANT_ID", ""),
            entra_client_id=os.getenv("ENTRA_CLIENT_ID", ""),
            entra_scope=os.getenv("ENTRA_SCOPE", "fgraf.use"),
            allowed_oids=_csv(os.getenv("ALLOWED_OIDS")),
            dkplus_base_url=os.getenv("DKPLUS_BASE_URL", "https://api.dkplus.is/api/v1").rstrip("/"),
            local_dev=os.getenv("FGRAF_LOCAL_DEV", "") == "1",
        )
