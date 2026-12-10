"""Leyndarmál lesin úr Azure Key Vault með managed identity þjónsins.

Gildin eru geymd í minni í 10 mínútur, svo nýr dkPlus token virkar án endurræsingar.
Leyndarmál eru aldrei skrifuð í log eða skilað til Claude.
"""

from __future__ import annotations

import os
import time

from .config import Settings

_TTL_SECONDS = 600

# Nöfn leyndarmála í Key Vault -> umhverfisbreyta sem má nota í staðinn við þróun á eigin vél
SECRET_NAMES = {
    "dkplus-token": "DKPLUS_TOKEN",
    "entra-client-secret": "ENTRA_CLIENT_SECRET",
    "jwt-signing-key": "JWT_SIGNING_KEY",
    "storage-encryption-key": "STORAGE_ENCRYPTION_KEY",
}


class SecretMissing(RuntimeError):
    pass


class Secrets:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._cache: dict[str, tuple[float, str]] = {}
        self._client = None

    def _kv(self):
        if self._client is None:
            from azure.identity import ManagedIdentityCredential
            from azure.keyvault.secrets import SecretClient

            cred = ManagedIdentityCredential(client_id=self._settings.managed_identity_client_id or None)
            self._client = SecretClient(vault_url=self._settings.key_vault_uri, credential=cred)
        return self._client

    def get(self, name: str) -> str:
        if name not in SECRET_NAMES:
            raise KeyError(f"Óþekkt leyndarmál: {name}")
        now = time.monotonic()
        hit = self._cache.get(name)
        if hit and now - hit[0] < _TTL_SECONDS:
            return hit[1]

        if self._settings.local_dev or not self._settings.key_vault_uri:
            value = os.getenv(SECRET_NAMES[name], "")
        else:
            from azure.core.exceptions import ResourceNotFoundError

            try:
                value = self._kv().get_secret(name).value or ""
            except ResourceNotFoundError:
                value = ""
        if not value:
            raise SecretMissing(f"Leyndarmálið '{name}' vantar í Key Vault.")
        self._cache[name] = (now, value)
        return value
