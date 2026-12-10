"""Innskráning með Microsoft Entra (FastMCP AzureProvider) + aðgangslisti notenda.

Þrjú lög:
1. Entra: aðeins FG RAF tenant, og aðeins notendur sem eru úthlutaðir appinu.
2. Hér: aðeins Entra object ID (oid) á ALLOWED_OIDS kemst í gegn (fail closed).
3. Aðeins redirect til Claude er leyft í OAuth-flæðinu.

OAuth-staða (skráðir clientar, tokenar) er geymd dulkóðuð (Fernet) í Azure Table
Storage, og JWT-undirritunarlykillinn er fastur úr Key Vault, svo endurræsing
skráir engan út.
"""

from __future__ import annotations

from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware, MiddlewareContext

from .config import Settings
from .secrets import Secrets

CLAUDE_REDIRECTS = [
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
]


def build_auth(settings: Settings, secrets: Secrets, credential: Any):
    from cryptography.fernet import Fernet
    from fastmcp.server.auth.providers.azure import AzureProvider
    from key_value.aio.stores.azure_tables import AzureTablesSanitizationStrategy, AzureTablesStore
    from key_value.aio.wrappers.encryption import FernetEncryptionWrapper

    store = AzureTablesStore(
        account_name=settings.storage_account,
        credential=credential,
        table_name="oauth",
        collection_sanitization_strategy=AzureTablesSanitizationStrategy(),
        key_sanitization_strategy=AzureTablesSanitizationStrategy(),
    )
    encrypted = FernetEncryptionWrapper(store, fernet=Fernet(secrets.get("storage-encryption-key").encode()))

    return AzureProvider(
        client_id=settings.entra_client_id,
        client_secret=secrets.get("entra-client-secret"),
        tenant_id=settings.entra_tenant_id,
        required_scopes=[settings.entra_scope],
        base_url=settings.base_url,
        additional_authorize_scopes=["openid", "profile", "email", "offline_access"],
        allowed_client_redirect_uris=CLAUDE_REDIRECTS,
        client_storage=encrypted,
        jwt_signing_key=secrets.get("jwt-signing-key"),
    )


def current_identity() -> tuple[str, str]:
    """(oid, nafn/netfang) innskráðs notanda, eða ('', '') ef enginn."""
    token = get_access_token()
    if token is None:
        return "", ""
    claims: dict[str, Any] = dict(token.claims or {})
    upstream = claims.get("upstream_claims") or {}
    oid = str(claims.get("oid") or upstream.get("oid") or "")
    who = str(
        claims.get("preferred_username")
        or upstream.get("preferred_username")
        or claims.get("upn")
        or claims.get("email")
        or upstream.get("email")
        or claims.get("name")
        or oid
    )
    return oid, who


class AllowedUsersMiddleware(Middleware):
    """Hafnar öllum MCP-beiðnum frá notendum sem eru ekki á ALLOWED_OIDS."""

    def __init__(self, allowed_oids: list[str], enabled: bool = True):
        self.allowed = {o.lower() for o in allowed_oids}
        self.enabled = enabled

    # initialize/ping mega fara í gegn svo Claude fái skýr villuboð í stað "tenging mistókst";
    # öllu sem snertir gögn eða tól er hafnað.
    OPEN_METHODS = {"initialize", "ping", "server/discover"}

    async def on_request(self, context: MiddlewareContext, call_next):
        if self.enabled and getattr(context, "method", None) not in self.OPEN_METHODS:
            oid, _ = current_identity()
            if not oid or oid.lower() not in self.allowed:
                raise ToolError("Aðgangur ekki leyfður fyrir þennan notanda.")
        return await call_next(context)
