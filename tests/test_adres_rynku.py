"""Osobny adres rynku w CRM z kilkoma rynkami: …/de/crm/ zawsze Niemcy, …/lt/crm/ zawsze Litwa (ta sama baza
i logowanie). W CRM z jednym rynkiem (PL) nic się nie zmienia. Ten sam plik w CRM PL i LT/DE."""
from datetime import datetime

import pytest

import crm

MULTI = len(crm.markets.MARKETS) > 1
pytestmark = pytest.mark.skipif(not MULTI, reason="tylko CRM z kilkoma rynkami")


@pytest.fixture
def leads():
    with crm.app.app_context():
        lt = crm.Lead(company="Adres Litauen UAB", stage="Nowy", market="lt", assigned_to=1, created_at=datetime.utcnow())
        de = crm.Lead(company="Adres Deutsch GmbH", stage="Nowy", market="de", assigned_to=1, created_at=datetime.utcnow())
        crm.db.session.add_all([lt, de])
        crm.db.session.commit()
        yield lt, de


def test_prefix_shows_only_its_market_and_keeps_links(leads):
    lt, de = leads
    c = crm.app.test_client()
    c.set_cookie("crm_market", "lt")  # przełącznik ustawiony na Litwę nie ma znaczenia pod /de
    html = c.get("/de/crm/leads?view=list").get_data(as_text=True)
    assert "Adres Deutsch GmbH" in html and "Adres Litauen UAB" not in html
    assert 'href="/de/crm/' in html, "linki zostają pod /de"
    assert 'href="/lt/crm/" target="_blank"' in html and "mkt-switch" in html, "drugi rynek: jego adres w nowej karcie"
    html = c.get("/lt/crm/leads?view=list").get_data(as_text=True)
    assert "Adres Litauen UAB" in html and "Adres Deutsch GmbH" not in html
    r = c.get("/de")
    assert r.status_code == 302 and r.headers["Location"].endswith("/de/crm/")


def test_lead_from_other_market_opens_under_its_address(leads):
    lt, de = leads
    c = crm.app.test_client()
    r = c.get(f"/de/crm/leads/{lt.id}?tab=x")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/lt/crm/leads/{lt.id}?tab=x")
    assert c.get(f"/de/crm/leads/{de.id}").status_code == 200


def test_requests_without_prefix_follow_the_page(leads):
    """fetch('/crm/…') w JavaScripcie strony pod /de — rynek z nagłówka Referer, nie z ciasteczka."""
    c = crm.app.test_client()
    c.set_cookie("crm_market", "lt")
    html = c.get("/crm/leads?view=list", headers={"Referer": "https://crm.example/de/crm/leads"}).get_data(as_text=True)
    assert "Adres Deutsch GmbH" in html and "Adres Litauen UAB" not in html and 'href="/de/crm/' in html
    html = c.get("/crm/leads?view=list").get_data(as_text=True)
    assert "Adres Litauen UAB" in html and "Adres Deutsch GmbH" not in html, "bez prefiksu — przełącznik jak dawniej"
    assert "/crm/rynek/de" in html


def test_switcher_under_prefix_goes_to_other_address():
    c = crm.app.test_client()
    r = c.get("/de/crm/rynek/lt")
    assert r.status_code == 302 and r.headers["Location"].endswith("/lt/crm/")
    r = c.get("/crm/rynek/lt", headers={"Referer": "https://crm.example/de/crm/leads"})
    assert r.headers["Location"].endswith("/lt/crm/"), "kliknięcie ze strony pod /de"
    r = c.get("/crm/rynek/de")
    assert "crm_market=de" in r.headers.get("Set-Cookie", ""), "bez prefiksu — przełącznik jak dawniej"


def test_login_returns_to_the_same_address(monkeypatch):
    monkeypatch.setenv("CRM_PASSWORD", "bardzo-dlugie-haslo-123")
    c = crm.app.test_client()
    r = c.get("/de/crm/leads?view=list")
    assert r.status_code == 302
    loc = r.headers["Location"]
    assert loc.startswith("/de/crm/login") and "next=/de/crm/leads" in loc
