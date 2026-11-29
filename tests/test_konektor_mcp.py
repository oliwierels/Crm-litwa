"""Konektor MCP (parts/konektor_mcp.py — ten sam plik w CRM PL i LT/DE): sekret w nagłówku zamiast w adresie, dawny
adres z sekretem do czasu wyłączenia (MCP_URL_SECRET=0), zapis użycia dla strony „Stan CRM”."""
import pytest

import crm

LT = "lt" in crm.markets.MARKETS
SECRET = "sekret-konektora-testowy-123"
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
BEARER = {"Authorization": f"Bearer {SECRET}"}


@pytest.fixture(scope="module")
def app():
    with crm.app.app_context():
        yield crm.app


@pytest.fixture(autouse=True)
def secret(app, monkeypatch):
    monkeypatch.setenv("MCP_SECRET", SECRET)
    monkeypatch.delenv("MCP_URL_SECRET", raising=False)
    monkeypatch.delenv("CRM_PASSWORD", raising=False)
    for via in ("header", "url"):
        row = crm.db.session.get(crm.AppSetting, crm._MCP_USE_KEY.format(via))
        if row is not None:
            crm.db.session.delete(row)
    crm.db.session.commit()
    yield


def call(path, payload=INIT, headers=None):
    return crm.app.test_client().post(path, json=payload, headers=headers or {})


def test_secret_in_header(app):
    r = call("/mcp/oliwier", headers=BEARER)
    assert r.status_code == 200 and r.json["result"]["serverInfo"]["name"] == "roborent-crm"
    assert call("/mcp/oliwier", headers={"X-MCP-Secret": SECRET}).status_code == 200
    assert call("/mcp/oliwier", headers={"Authorization": f"bearer  {SECRET} "}).status_code == 200
    tools = call("/mcp/bartek", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, BEARER)
    assert tools.status_code == 200 and tools.json["result"]["tools"]
    for bad in ({}, {"Authorization": "Bearer zly-sekret"}, {"Authorization": SECRET}, {"X-MCP-Secret": "zly"}):
        r = call("/mcp/oliwier", headers=bad)
        assert r.status_code == 401 and "Authorization: Bearer" in r.json["error"], bad
    assert not crm._mcp_secret_ok("zółć", SECRET), "znaki spoza ASCII w nagłówku nie wywracają porównania"
    assert call("/mcp/nikt", headers=BEARER).status_code == 404
    st = crm.mcp_status()
    assert st["configured"] and st["header"] is not None and st["url"] is None and not st["url_recent"]


def test_old_url_works_until_switched_off(app, monkeypatch):
    assert call(f"/mcp/{SECRET}/oliwier").status_code == 200
    st = crm.mcp_status()
    assert st["url"] is not None and st["url_recent"], "strona „Stan CRM” widzi, że dawny adres jest w użyciu"
    assert call("/mcp/zly-sekret/oliwier").status_code == 404
    monkeypatch.setenv("MCP_URL_SECRET", "0")
    assert call(f"/mcp/{SECRET}/oliwier").status_code == 404, "po wyłączeniu dawny adres nie działa"
    assert call("/mcp/oliwier", headers=BEARER).status_code == 200, "nagłówek działa dalej"


def test_connector_needs_no_crm_login_and_disappears_without_secret(app, monkeypatch):
    monkeypatch.setenv("CRM_PASSWORD", "dobre-dlugie-haslo-123")
    assert call("/mcp/oliwier", headers=BEARER).status_code == 200, "konektor chroni MCP_SECRET, nie hasło CRM"
    assert call(f"/mcp/{SECRET}/oliwier").status_code == 200
    monkeypatch.delenv("MCP_SECRET")
    assert call("/mcp/oliwier", headers=BEARER).status_code == 404
    assert call(f"/mcp/{SECRET}/oliwier").status_code == 404


def test_status_page_shows_connector(app):
    call(f"/mcp/{SECRET}/oliwier")
    c = crm.app.test_client()
    if LT:
        c.set_cookie("crm_market", "lt")
    html = c.get("/crm/stan").get_data(as_text=True)
    assert "Konektor MCP" in html and "Nowy adres + nagłówek" in html and "MCP_URL_SECRET=0" in html
    assert SECRET not in html, "strona nie pokazuje sekretu"
