"""Prófanir gegn gervi-DK. Enginn raunverulegur token, ekkert net."""

from __future__ import annotations

import json

import httpx
import pytest
from fastmcp import Client

from fgraf_mcp.audit import Audit, MemorySink
from fgraf_mcp.config import Settings
from fgraf_mcp.dk import DkBlocked, DkClient, is_allowed, seg
from fgraf_mcp.server import create_app, create_server

EMP = "0101011234"  # gervi-kennitala

PROJECTS = [
    {"Number": "vidaras39", "Name": "Viðarás 39", "Status": "InProgress", "CustomerNameToBill": "", "Worker": EMP},
    {"Number": "hofn12", "Name": "Hafnarbraut 12", "Status": "NotStarted", "CustomerNameToBill": "Jón Jónsson"},
    {"Number": "gamalt1", "Name": "Gamalt verk", "Status": "Finished"},
]
CUSTOMERS = [
    {"Number": "1111", "Name": "Jón Jónsson", "Email": "jon@example.is", "Phone": "8881234", "Ledger": {"x": 1}},
    {"Number": "2222", "Name": "Hornafjarðarhöfn", "Email": "hofn@example.is"},
]
PRODUCTS = [
    {"ItemCode": "01", "Description": "Raflagnavinna", "UnitPrice1": 10500},
    {"ItemCode": "20", "Description": "Akstur innanbæjar", "UnitPrice1": 5200},
]


def fake_dk(calls: list[str]):
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(f"{req.method} {req.url.path}?{req.url.query.decode()}")
        assert req.headers["authorization"] == "bearer TEST"
        p = req.url.path.removeprefix("/api/v1").lower()
        if p == "/company":
            return httpx.Response(200, json={"Name": "FG RAF ehf"})
        if p == "/general/employee":
            return httpx.Response(200, json=[{"Number": EMP, "Name": "Felix"}])
        if p.startswith("/project/page/1/"):
            return httpx.Response(200, json=PROJECTS)
        if p == "/project/vidaras39":
            return httpx.Response(200, json=PROJECTS[0])
        if p.startswith("/project/transaction/page/"):
            return httpx.Response(200, json=[{"Employee": EMP, "Quantity": 3, "Text": "Lagnir", "Nested": {"a": 1}}])
        if p == "/project/vidaras39/invoice":
            return httpx.Response(404)
        if p.startswith("/customer/page/1/"):
            return httpx.Response(200, json=CUSTOMERS)
        if p.startswith("/product/page/1/"):
            return httpx.Response(200, json=PRODUCTS)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


@pytest.fixture
def env():
    calls: list[str] = []
    sink = MemorySink()
    dk = DkClient(lambda: "TEST", transport=fake_dk(calls))
    mcp = create_server(Settings(local_dev=True), dk, Audit(sink))
    return mcp, calls, sink, dk


def data(result):
    if result.structured_content is not None:
        sc = result.structured_content
        return sc.get("result", sc)
    return json.loads(result.content[0].text)


# ----------------------------------------------------------- öryggisreglur


@pytest.mark.parametrize(
    "method,path",
    [
        ("DELETE", "/general/table/Customer"),
        ("PUT", "/general/table/x/y"),
        ("POST", "/company/action"),
        ("PUT", "/company/sync"),
        ("GET", "/Token"),
        ("DELETE", "/sales/invoice/1"),
        ("DELETE", "/Customer/1"),
        ("POST", "/generalLedger/journal"),
        ("PUT", "/general/employee/123"),
        ("POST", "/general/employee/123/work"),  # skrif ekki komin í fasa 1
        ("POST", "/sales/invoice"),
        ("GET", "/project/a/b/c"),
        ("GET", "/generalledger/account"),
    ],
)
def test_blocked(method, path):
    assert not is_allowed(method, path)


def test_allowed():
    assert is_allowed("GET", "/project/page/1/200")
    assert is_allowed("GET", "/project/vidaras39")
    assert is_allowed("get", "/Customer/page/2/50")


@pytest.mark.parametrize("bad", ["", "a/b", "..", "x?post=true", "a#b", "a\\b"])
def test_seg_rejects(bad):
    with pytest.raises(DkBlocked):
        seg(bad)


async def test_blocked_never_hits_network():
    calls: list[str] = []
    dk = DkClient(lambda: "TEST", transport=fake_dk(calls))
    with pytest.raises(DkBlocked):
        await dk.request("DELETE", "/general/table/Customer")
    with pytest.raises(DkBlocked):
        await dk.get("/project/page/1/10", post="true")
    assert calls == []


async def test_missing_token_message():
    def boom() -> str:
        raise RuntimeError("secret value should never leak")

    dk = DkClient(boom, transport=fake_dk([]))
    with pytest.raises(Exception) as e:
        await dk.get("/company")
    assert "dkplus-token" in str(e.value)
    assert "leak" not in str(e.value)


# ---------------------------------------------------------------- tól


async def test_tools_are_read_only(env):
    mcp, *_ = env
    async with Client(mcp) as c:
        tools = await c.list_tools()
    names = {t.name for t in tools}
    assert names == {"heilsa", "opin_verk", "verk", "vidskiptavinir", "vorur"}
    assert all(t.annotations and t.annotations.readOnlyHint for t in tools)


async def test_heilsa(env):
    mcp, *_ = env
    async with Client(mcp) as c:
        r = data(await c.call_tool("heilsa", {}))
    assert r["dk"] == "í lagi" and r["fyrirtaeki"] == "FG RAF ehf" and r["starfsmenn"] == 1


async def test_opin_verk_filters_closed_and_masks_kennitala(env):
    mcp, calls, sink, _ = env
    async with Client(mcp) as c:
        r = data(await c.call_tool("opin_verk", {}))
        r2 = data(await c.call_tool("opin_verk", {"leit": "jón"}))
    assert [v["Number"] for v in r["verk"]] == ["hofn12", "vidaras39"]
    assert EMP not in json.dumps(r, ensure_ascii=False)
    assert [v["Number"] for v in r2["verk"]] == ["hofn12"]
    assert [e["tool"] for e in sink.entries] == ["opin_verk", "opin_verk"]
    assert all(e["ok"] for e in sink.entries)
    # skyndiminni: verklisti sóttur einu sinni
    assert sum("/project/page/" in c for c in calls) == 1


async def test_verk_details(env):
    mcp, *_ = env
    async with Client(mcp) as c:
        r = data(await c.call_tool("verk", {"numer": "vidaras39"}))
    assert r["verk"]["Name"] == "Viðarás 39"
    assert r["faerslur_fjoldi"] == 1
    assert r["faerslur"][0]["Employee"] == "Felix"  # kennitala -> nafn
    assert "Nested" not in r["faerslur"][0]
    assert r["reikningar"] == []


async def test_verk_bad_number_is_error_and_audited(env):
    mcp, calls, sink, _ = env
    async with Client(mcp) as c:
        with pytest.raises(Exception):
            await c.call_tool("verk", {"numer": "../general/table"})
    assert not any("general/table" in c for c in calls)
    assert sink.entries[-1]["ok"] is False


async def test_vidskiptavinir(env):
    mcp, *_ = env
    async with Client(mcp) as c:
        r = data(await c.call_tool("vidskiptavinir", {"leit": "hornafj"}))
    assert r["fjoldi"] == 1 and r["vidskiptavinir"][0]["Number"] == "2222"
    assert "Ledger" not in r["vidskiptavinir"][0]


async def test_vorur(env):
    mcp, *_ = env
    async with Client(mcp) as c:
        r = data(await c.call_tool("vorur", {"leit": "akstur"}))
    assert r["vorur"] == [{"ItemCode": "20", "Description": "Akstur innanbæjar", "UnitPrice1": 5200}]


# ------------------------------------------------------ aðgangsstýring


async def test_unknown_user_denied_when_auth_on():
    dk = DkClient(lambda: "TEST", transport=fake_dk([]))
    mcp = create_server(Settings(local_dev=False, allowed_oids=["11111111-1111-1111-1111-111111111111"]), dk, Audit(MemorySink()))
    async with Client(mcp) as c:
        with pytest.raises(Exception, match="Aðgangur ekki leyfður"):
            await c.call_tool("heilsa", {})


async def test_empty_allowlist_fails_closed():
    dk = DkClient(lambda: "TEST", transport=fake_dk([]))
    mcp = create_server(Settings(local_dev=False, allowed_oids=[]), dk, Audit(MemorySink()))
    async with Client(mcp) as c:
        with pytest.raises(Exception, match="Aðgangur ekki leyfður"):
            await c.call_tool("heilsa", {})


async def test_http_healthz_and_auth_required():
    """Með Entra-innskráningu: /healthz opið, /mcp krefst innskráningar."""
    from fgraf_mcp.auth import build_auth

    class FakeSecrets:
        def get(self, name):
            from cryptography.fernet import Fernet

            return {"storage-encryption-key": Fernet.generate_key().decode()}.get(name, "x" * 48)

    s = Settings(
        base_url="https://fgraf-mcp.example.azurecontainerapps.io",
        storage_account="stfake",
        entra_tenant_id="7df2933c-b1d9-4da2-a24c-081c597c2e7a",
        entra_client_id="00000000-0000-0000-0000-000000000001",
        allowed_oids=["x"],
    )

    class FakeCred:
        async def get_token(self, *a, **k):
            raise RuntimeError("no network in tests")

    auth = build_auth(s, FakeSecrets(), FakeCred())
    app = create_app(s, DkClient(lambda: "TEST", transport=fake_dk([])), Audit(MemorySink()), auth=auth)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=s.base_url) as http:
        assert (await http.get("/healthz")).json() == {"ok": True}
        r = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                            headers={"Accept": "application/json, text/event-stream"})
        assert r.status_code == 401
        assert "resource_metadata" in r.headers.get("www-authenticate", "")
        meta = await http.get("/.well-known/oauth-protected-resource/mcp")
        assert meta.status_code == 200
        assert meta.json()["resource"].startswith(s.base_url)
