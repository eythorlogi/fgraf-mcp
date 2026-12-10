"""DK adapter: eini staðurinn sem talar við dkPlus API.

Öryggi er í kóðanum sjálfum, ekki bara í leiðbeiningum til Claude:
- Aðeins slóðir á ALLOWLIST eru leyfðar; allt annað er stöðvað áður en beiðni fer út.
- Í fasa 1 eru eingöngu GET-beiðnir á listanum (enginn skrifaðgangur).
- `post=true` (læsir línum og reikningsfærir) er alltaf stöðvað.
- Tokeninn er aldrei skráður eða skilað.
"""

from __future__ import annotations

import re
from typing import Any, Callable
from urllib.parse import quote

import httpx

# (aðferð, slóð sem regex miðað við /api/v1). Hástafir skipta ekki máli.
ALLOWLIST: list[tuple[str, str]] = [
    ("GET", r"/company"),
    ("GET", r"/permission"),
    ("GET", r"/general/employee"),
    ("GET", r"/project/page/\d+/\d+"),
    ("GET", r"/project/[^/]+"),
    ("GET", r"/project/[^/]+/invoice"),
    ("GET", r"/project/transaction/page/\d+/\d+"),
    ("GET", r"/customer/page/\d+/\d+"),
    ("GET", r"/customer/[^/]+"),
    ("GET", r"/customer/[^/]+/project"),
    ("GET", r"/product/page/\d+/\d+"),
    ("GET", r"/vendor/invoice/unprocessed"),
]
_COMPILED = [(m, re.compile(p, re.IGNORECASE)) for m, p in ALLOWLIST]


class DkError(RuntimeError):
    """Villa sem má sýna notanda (á íslensku, án leyndarmála)."""


class DkBlocked(DkError):
    """Beiðni sem öryggisreglur leyfa ekki."""


def is_allowed(method: str, path: str) -> bool:
    method = method.upper()
    return any(m == method and rx.fullmatch(path) for m, rx in _COMPILED)


def seg(value: str | int) -> str:
    """Örugg slóðarhluti: engin skástrik, punktar-ferðalög eða tóm gildi."""
    s = str(value).strip()
    if not s or "/" in s or "\\" in s or s in {".", ".."} or "?" in s or "#" in s:
        raise DkBlocked(f"Ógilt gildi í slóð: {s!r}")
    return quote(s, safe="")


class DkClient:
    def __init__(
        self,
        token_provider: Callable[[], str],
        base_url: str = "https://api.dkplus.is/api/v1",
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 20.0,
    ):
        self._token = token_provider
        self._base = base_url.rstrip("/")
        self._http = httpx.AsyncClient(transport=transport, timeout=timeout)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def request(self, method: str, path: str, params: dict[str, Any] | None = None) -> Any:
        method = method.upper()
        params = {k: v for k, v in (params or {}).items() if v is not None}
        if not is_allowed(method, path):
            raise DkBlocked(f"Óheimil aðgerð gegn DK: {method} {path}")
        for k, v in params.items():
            if k.lower() == "post" and str(v).lower() not in {"false", "0"}:
                raise DkBlocked("post=true er aldrei leyft án sérstaks samþykkis.")
        try:
            token = self._token()
        except Exception:  # noqa: BLE001 - segjum aldrei meira en þetta um tokeninn
            raise DkError("DK-tokeninn vantar eða er ekki aðgengilegur (Key Vault: dkplus-token).") from None
        try:
            r = await self._http.request(
                method,
                self._base + path,
                params=params,
                headers={"Authorization": f"bearer {token}", "Accept": "application/json"},
            )
        except httpx.HTTPError as e:
            raise DkError(f"Næ ekki sambandi við DK ({type(e).__name__}).") from None
        if r.status_code == 401:
            raise DkError("DK hafnaði aðgangi (token rangur, útrunninn eða án heimildar).")
        if r.status_code == 404:
            raise DkError("Fannst ekki í DK.")
        if r.status_code >= 400:
            detail = r.text[:300].replace("\n", " ")
            raise DkError(f"DK skilaði villu {r.status_code}: {detail}")
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return r.text

    async def get(self, path: str, **params: Any) -> Any:
        return await self.request("GET", path, params)

    async def get_all(self, prefix: str, count: int = 200, max_pages: int = 25, **params: Any) -> list[dict]:
        """Sækir allar síður af /{prefix}/page/{page}/{count}."""
        out: list[dict] = []
        for page in range(1, max_pages + 1):
            rows = await self.get(f"{prefix}/page/{page}/{count}", **params) or []
            if not isinstance(rows, list):
                break
            out.extend(rows)
            if len(rows) < count:
                break
        return out
