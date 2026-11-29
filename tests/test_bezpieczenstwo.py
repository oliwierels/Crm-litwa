"""Logowanie i bezpieczeństwo stron (parts/logowanie.py — ten sam plik w CRM PL i LT/DE): hasło, blokada zgadywania,
nagłówki bezpieczeństwa, bezpieczne ciasteczka, powrót tylko na strony CRM, alarmy strażnika."""
import pytest

import crm

LT = "lt" in crm.markets.MARKETS
PASS = "dobre-dlugie-haslo-123"


@pytest.fixture(scope="module")
def app():
    with crm.app.app_context():
        yield crm.app


@pytest.fixture(autouse=True)
def clean_limits():
    crm._login_fails.clear()
    crm._login_global.clear()
    yield
    crm._login_fails.clear()
    crm._login_global.clear()


def client():
    c = crm.app.test_client()
    if LT:
        c.set_cookie("crm_market", "lt")
    return c


def cookie(resp, name):
    return next((v for k, v in resp.headers.items() if k == "Set-Cookie" and v.startswith(name + "=")), "")


def test_security_headers(app, monkeypatch):
    monkeypatch.delenv("CRM_PASSWORD", raising=False)
    r = client().get("/crm/leads")
    assert r.status_code == 200
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "SAMEORIGIN", "CRM nie da się osadzić w cudzej stronie"
    assert r.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "Strict-Transport-Security" not in r.headers, "HSTS tylko po https"
    r = client().get("/crm/leads", base_url="https://crm.example")
    assert r.headers["Strict-Transport-Security"].startswith("max-age=")
    r = client().get("/f/nie-ma-takiego-formularza")
    assert "X-Frame-Options" not in r.headers, "formularz dla klienta można osadzić na stronie www"


def test_password_required_except_public_entries(app, monkeypatch):
    monkeypatch.setenv("CRM_PASSWORD", PASS)
    c = client()
    r = c.get("/crm/leads")
    assert r.status_code == 302 and "/crm/login" in r.headers["Location"]
    assert c.get("/crm/api/activities").status_code == 401, "zapytania w tle dostają 401, a nie stronę logowania"
    assert c.get("/crm/login").status_code == 200
    for path in ("/f/nie-ma-takiego-formularza", "/mcp/zly-sekret/oliwier"):  # formularz klienta i konektor
        r = c.get(path)
        assert r.status_code != 302 and "/crm/login" not in r.headers.get("Location", ""), path
    assert c.post("/crm/login", data={"password": "zle"}).status_code == 401
    assert c.post("/crm/login", data={"password": PASS + " "}).status_code == 401
    r = c.post("/crm/login", data={"password": PASS, "next": "/crm/leads", "user_id": "2"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/crm/leads")
    user = cookie(r, "crm_user")
    assert user.startswith("crm_user=2;") and "HttpOnly" in user and "SameSite=Lax" in user
    assert "HttpOnly" in cookie(r, "session")
    r = c.get("/crm/leads")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "private"
    r = c.post("/crm/login", data={"password": PASS, "next": "https://evil.example/"})
    assert "evil" not in r.headers["Location"], "po zalogowaniu tylko strona tego CRM"
    c.get("/crm/logout")
    assert c.get("/crm/leads").status_code == 302


def test_password_change_logs_everyone_out(app, monkeypatch):
    monkeypatch.setenv("CRM_PASSWORD", PASS)
    c = client()
    assert c.post("/crm/login", data={"password": PASS}).status_code == 302
    assert c.get("/crm/leads").status_code == 200
    monkeypatch.setenv("CRM_PASSWORD", PASS + "-nowe")
    assert c.get("/crm/leads").status_code == 302


def test_guessing_blocked_per_address_and_from_many_addresses(app, monkeypatch):
    monkeypatch.setenv("CRM_PASSWORD", PASS)
    c = client()
    for _ in range(crm.LOGIN_MAX_FAILS):
        assert c.post("/crm/login", data={"password": "zgaduje"}).status_code == 401
    r = c.post("/crm/login", data={"password": PASS})
    assert r.status_code == 429, "po serii błędów nawet dobre hasło z tego adresu czeka kwadrans"
    other = {"REMOTE_ADDR": "10.0.0.2"}
    assert c.post("/crm/login", data={"password": PASS}, environ_base=other).status_code == 302, "inny adres wchodzi"

    crm._login_fails.clear()
    crm._login_global.clear()
    monkeypatch.setattr(crm, "LOGIN_GLOBAL_MAX", 5)
    for i in range(5):  # zgadywanie rozproszone: każdy adres tylko raz
        assert client().post("/crm/login", data={"password": "x"},
                             environ_base={"REMOTE_ADDR": f"10.1.0.{i}"}).status_code == 401
    r = client().post("/crm/login", data={"password": PASS}, environ_base={"REMOTE_ADDR": "10.2.0.1"})
    assert r.status_code == 429 and "wstrzymane" in r.get_data(as_text=True)


def test_user_switch_stays_inside_crm(app, monkeypatch):
    monkeypatch.delenv("CRM_PASSWORD", raising=False)
    c = client()
    r = c.get("/crm/set_user/2", headers={"Referer": "https://evil.example/kradnij"})
    assert r.status_code == 302 and "evil" not in r.headers["Location"]
    r = c.get("/crm/set_user/2", headers={"Referer": "http://localhost/crm/leads?widok=lista"})
    assert r.headers["Location"].endswith("/crm/leads?widok=lista")
    assert "HttpOnly" in cookie(r, "crm_user")
    r = c.get("/crm/set_user/999")
    assert not cookie(r, "crm_user"), "nieistniejąca osoba — ciasteczko bez zmian"


def test_health_security_alarms(app, monkeypatch):
    for k in ("RAILWAY_ENVIRONMENT", "RAILWAY_PUBLIC_DOMAIN", "CRM_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    assert crm.health_security() == {}, "lokalnie i w testach bez alarmów"
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    monkeypatch.setenv("SECRET_KEY", "k" * 40)
    alarm = crm.health_security()["security:password"]
    assert alarm["level"] == "red" and "CRM_PASSWORD" in alarm["detail"]
    assert crm.health.classify("security:password", alarm)[0] == "human", "tylko człowiek ustawi hasło w Railway"
    monkeypatch.setenv("CRM_PASSWORD", "krotkie")
    assert crm.health_security()["security:password"]["level"] == "yellow"
    monkeypatch.setenv("CRM_PASSWORD", PASS)
    assert crm.health_security() == {}
    monkeypatch.delenv("SECRET_KEY")
    alarm = crm.health_security()["security:secret_key"]
    assert alarm["level"] == "red" and crm.health.classify("security:secret_key", alarm)[0] == "human"
