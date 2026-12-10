"""FG RAF MCP þjónn – "Skrifstofan".

Fasi 1: aðeins lestrartól (verk, viðskiptavinir, vörur, heilsa). Engar skrifaðgerðir.
"""

from __future__ import annotations

import time
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware, MiddlewareContext
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from .audit import Audit
from .auth import AllowedUsersMiddleware, current_identity
from .config import Settings
from .dk import DkClient, DkError, seg

INSTRUCTIONS = """\
Þú ert skrifstofuaðstoð FG RAF ehf. (rafverktaki, Höfn í Hornafirði) og talar íslensku.
Tólin lesa gögn úr bókhaldskerfinu DK. Í þessari útgáfu eru eingöngu lestrartól: þú getur
ekki skráð tíma, búið til reikninga eða breytt neinu í DK enn þá. Ef beðið er um það, segðu
að sú aðgerð sé ekki komin í tenginguna.
Skáldaðu aldrei verknúmer, viðskiptavini, upphæðir eða tíma: notaðu aðeins það sem tólin skila.
Svaraðu stutt og skýrt; Felix les oft í símanum.
"""

CLOSED_STATUSES = {"finished", "closed", "canceled", "cancelled", "done", "invoiced"}
PROJECT_FIELDS = ["Number", "Name", "CustomerToBill", "CustomerNameToBill", "Status", "Group", "Modified"]
CUSTOMER_FIELDS = ["Number", "Name", "Email", "Phone", "Mobile", "Address1", "Address2", "ZipCode", "City"]
PRODUCT_FIELDS = ["ItemCode", "Number", "Description", "Name", "Unit", "UnitPrice1", "UnitPrice", "Price", "Inactive"]
CACHE_SECONDS = 600


def pick(row: dict[str, Any], keys: list[str]) -> dict[str, Any]:
    return {k: row[k] for k in keys if k in row and row[k] not in (None, "")}


def scalars(row: dict[str, Any], limit: int = 25) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if isinstance(v, (str, int, float, bool)) and v not in ("", None)}
    return dict(list(out.items())[:limit])


def is_open(project: dict[str, Any]) -> bool:
    status = str(project.get("Status") or "").lower()
    return status not in CLOSED_STATUSES


class _Cache:
    def __init__(self) -> None:
        self._data: dict[str, tuple[float, Any]] = {}

    async def get(self, key: str, loader):
        hit = self._data.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        value = await loader()
        self._data[key] = (time.monotonic(), value)
        return value


class AuditMiddleware(Middleware):
    def __init__(self, audit: Audit):
        self.audit = audit

    async def on_call_tool(self, context: MiddlewareContext, call_next):
        started = time.monotonic()
        name = getattr(context.message, "name", "?")
        args = getattr(context.message, "arguments", None) or {}
        _, who = current_identity()
        try:
            result = await call_next(context)
        except Exception as e:
            await self.audit.record(user=who, tool=name, args=args, ok=False, started=started, error=str(e))
            raise
        await self.audit.record(user=who, tool=name, args=args, ok=True, started=started)
        return result


def create_server(settings: Settings, dk: DkClient, audit: Audit, auth: Any = None) -> FastMCP:
    middleware: list[Middleware] = [
        AllowedUsersMiddleware(settings.allowed_oids, enabled=not settings.local_dev),
        AuditMiddleware(audit),
    ]
    mcp = FastMCP(
        name="FG RAF – Skrifstofan",
        instructions=INSTRUCTIONS,
        auth=auth,
        middleware=middleware,
        mask_error_details=True,
    )
    cache = _Cache()

    async def employees() -> list[dict]:
        return await cache.get("employees", lambda: dk.get("/general/employee")) or []

    async def scrub(value: Any) -> Any:
        """Setur nafn starfsmanns í stað starfsmannanúmers (kennitölu) í gögnum."""
        names = {str(e.get("Number")): str(e.get("Name") or "starfsmaður") for e in await employees() if e.get("Number")}

        def walk(v: Any) -> Any:
            if isinstance(v, dict):
                return {k: walk(x) for k, x in v.items()}
            if isinstance(v, list):
                return [walk(x) for x in v]
            if isinstance(v, str) and v in names:
                return names[v]
            return v

        return walk(value)

    async def all_projects() -> list[dict]:
        return await cache.get("projects", lambda: dk.get_all("/project"))

    async def all_customers() -> list[dict]:
        return await cache.get("customers", lambda: dk.get_all("/customer"))

    async def all_products() -> list[dict]:
        return await cache.get("products", lambda: dk.get_all("/product"))

    def dk_errors(fn):
        async def run(*a, **kw):
            try:
                return await fn(*a, **kw)
            except DkError as e:
                raise ToolError(str(e)) from None

        return run

    # ------------------------------------------------------------------ tól

    @mcp.tool(annotations={"readOnlyHint": True, "title": "Staða tengingar"})
    async def heilsa() -> dict:
        """Athugar hvort tengingin við DK virki og hver er skráður inn."""
        _, who = current_identity()
        out: dict[str, Any] = {"thjonn": "í lagi", "notandi": who or "(þróun)"}
        try:
            company = await dk.get("/company")
            emps = await employees()
            out["dk"] = "í lagi"
            if isinstance(company, dict):
                out["fyrirtaeki"] = company.get("Name") or company.get("CompanyName")
            out["starfsmenn"] = len(emps)
        except DkError as e:
            out["dk"] = f"villa: {e}"
        return out

    @mcp.tool(annotations={"readOnlyHint": True, "title": "Opin verk"})
    async def opin_verk(
        leit: Annotated[str | None, Field(description="Valfrjálst: hluti af verknúmeri, heiti verks eða nafni viðskiptavinar")] = None,
    ) -> dict:
        """Listi yfir opin verk (verknúmer, heiti, viðskiptavinur, staða) úr DK."""

        @dk_errors
        async def run():
            rows = [p for p in await all_projects() if is_open(p)]
            if leit:
                q = leit.lower()
                rows = [
                    p
                    for p in rows
                    if q in str(p.get("Number", "")).lower()
                    or q in str(p.get("Name", "")).lower()
                    or q in str(p.get("CustomerNameToBill", "")).lower()
                ]
            rows.sort(key=lambda p: str(p.get("Number", "")))
            return {"fjoldi": len(rows), "verk": [pick(p, PROJECT_FIELDS) for p in rows[:100]]}

        return await scrub(await run())

    @mcp.tool(annotations={"readOnlyHint": True, "title": "Eitt verk"})
    async def verk(numer: Annotated[str, Field(description="Verknúmer í DK, t.d. vidaras39")]) -> dict:
        """Upplýsingar um eitt verk: grunnupplýsingar, nýjustu færslur (tímar, efni) og reikningar."""

        @dk_errors
        async def run():
            nr = seg(numer)
            project = await dk.get(f"/project/{nr}")
            tx = await dk.get("/project/transaction/page/1/100", project=numer) or []
            try:
                invoices = await dk.get(f"/project/{nr}/invoice") or []
            except DkError:
                invoices = []
            tx = tx if isinstance(tx, list) else []
            invoices = invoices if isinstance(invoices, list) else []
            return {
                "verk": pick(project, PROJECT_FIELDS) if isinstance(project, dict) else project,
                "faerslur_fjoldi": len(tx),
                "faerslur": [scalars(t) for t in tx[:50]],
                "reikningar": [scalars(i, 12) for i in invoices[:20]],
            }

        return await scrub(await run())

    @mcp.tool(annotations={"readOnlyHint": True, "title": "Viðskiptavinir"})
    async def vidskiptavinir(
        leit: Annotated[str, Field(description="Hluti af nafni, númeri, netfangi eða síma viðskiptavinar")],
    ) -> dict:
        """Leitar að viðskiptavinum í DK (hámark 25 niðurstöður)."""

        @dk_errors
        async def run():
            q = leit.lower().strip()
            if len(q) < 2:
                raise ToolError("Leitarorð þarf að vera minnst 2 stafir.")
            hits = [
                c
                for c in await all_customers()
                if any(q in str(c.get(k, "")).lower() for k in ("Name", "Number", "Email", "Phone", "Mobile"))
            ]
            return {"fjoldi": len(hits), "vidskiptavinir": [pick(c, CUSTOMER_FIELDS) for c in hits[:25]]}

        return await run()

    @mcp.tool(annotations={"readOnlyHint": True, "title": "Vörur og verð"})
    async def vorur(
        leit: Annotated[str | None, Field(description="Valfrjálst: hluti af vörunúmeri eða heiti")] = None,
    ) -> dict:
        """Vörur og verðskrá úr DK (t.d. Raflagnavinna, Akstur, Verkfæragjald). Verð án VSK."""

        @dk_errors
        async def run():
            rows = await all_products()
            if leit:
                q = leit.lower()
                rows = [p for p in rows if any(q in str(v).lower() for v in pick(p, PRODUCT_FIELDS).values())]
            return {"fjoldi": len(rows), "vorur": [pick(p, PRODUCT_FIELDS) or scalars(p, 8) for p in rows[:100]]}

        return await run()

    # ------------------------------------------------------------- heilsa

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True})

    return mcp


def create_app(settings: Settings, dk: DkClient, audit: Audit, auth: Any = None):
    mcp = create_server(settings, dk, audit, auth)
    hosts = [h for h in {settings.host, "localhost", "localhost:8000", "127.0.0.1", "127.0.0.1:8000", "testserver"} if h]
    return mcp.http_app(path="/mcp", stateless_http=True, allowed_hosts=hosts)
