"""Ścieżki z pieniędzmi w CRM LT/DE: cennik w EUR (pricing.py — nocleg zawsze, cena minimalna, kwoty policzone ręcznie
z cennika rynku w market.py), oferta PDF po litewsku i niemiecku (offers.py) i szkic faktury dla klienta z Litwy."""
import io
import json
from datetime import datetime, timedelta

import pytest
from pypdf import PdfReader

import crm
import offers
import pricing

RATE_ENV = ("CALC_BASE_8H", "CALC_KM_RATE", "CALC_LODGING", "CALC_MIN_PRICE")


@pytest.fixture(scope="module")
def app():
    with crm.app.app_context():
        yield crm.app


@pytest.fixture
def lt(monkeypatch):
    for name in RATE_ENV:
        for suffix in ("", "_LT", "_DE"):
            monkeypatch.delenv(name + suffix, raising=False)
    return pricing.rates("lt")


def test_market_rates(lt, monkeypatch):
    assert (lt["base"], lt["km"], lt["lodging"], lt["min"]) == (2100, 0.75, 70, 1900)
    de = pricing.rates("de")
    assert (de["base"], de["km"], de["lodging"], de["min"]) == (2500, 0.75, 120, 1900)
    monkeypatch.setenv("CALC_BASE_8H_DE", "2700")
    assert pricing.rates("de")["base"] == 2700, "stawkę rynku zmienia się w Railway"


@pytest.mark.parametrize("hours,km,total,rounded", [
    (8, 0, 2170, 2200),     # 2100 + nocleg 70
    (8, 100, 2320, 2300),   # + dojazd 100 km × 0,75 € × 2 = 150
    (4, 0, 1900, 1900),     # 1575 + 70 = 1645 → cena minimalna 1900
    (2, 0, 1900, 1900),     # 1050 + 70 → cena minimalna
])
def test_lt_packages(lt, hours, km, total, rounded):
    q = pricing.quote(hours, km, r=lt)
    assert (q["total"], q["rounded"]) == (total, rounded)
    assert q["nights"] == 1 and q["round_trips"] == 1, "na Litwie zawsze nocleg i jeden dojazd"


def test_lt_minimum_cap_and_days(lt):
    q = pricing.quote(2, 0, r=lt)
    assert (q["subtotal"], q["min_raise"], q["total"]) == (1120, 780, 1900)
    q = pricing.quote(8, 1000, r=lt)  # dojazd 1500 + nocleg 70 > 30% z 3670 → cena tak, by było 30%
    assert (q["travel"], q["lodging"], q["raise_by"], q["total"], q["rounded"]) == (1500, 70, 1564, 5234, 5300)
    q = pricing.quote(8, 200, days=2, r=lt)  # 2 × 2100 + dojazd 300 + 2 noclegi 140, −10%
    assert (q["onsite"], q["travel"], q["lodging"], q["subtotal"], q["discount"], q["total"], q["rounded"]) == \
        (4200, 300, 140, 4640, 464, 4176, 4200)
    de = pricing.rates("de")
    assert pricing.quote(8, 0, r=de)["total"] == 2620


def test_round_price_and_breakdown(lt):
    assert [pricing.round_price(x) for x in (2024, 2025, 2100, 2125, 2149)] == [2000, 2100, 2100, 2200, 2200]
    assert pricing.ROUND_TO == 100  # krok to pełne setki (nie 50) — tak liczy round_price i tak pokazuje kalkulator
    text = pricing.describe(pricing.quote(2, 0, r=lt))
    assert "Wycena: 2 h na miejscu = 1 050 €" in text and "Nocleg: +70 €" in text
    assert "Cena minimalna 1 900 € → +780 €" in text and text.endswith("do oferty: 1 900 €")


# ---------- oferta PDF ----------

OFFER = {"client": "Viešbutis Vilnius", "price": "2 300 €", "price_title": "Paketas 8 h", "intro": "Robotas G1.",
         "cover": [{"label": "Data", "value": "2026-12-12"}, {"label": "Vieta", "value": "Vilnius"}],
         "cards": [{"label": "Programa", "title": "Pasveikinimas", "items": ["Pokalbiai su svečiais"]},
                   {"label": "Kaina", "title": "Aptarnavimas", "items": ["Operatorius", "Atvykimas"]}]}


def pdf_text(pdf):
    return " ".join(" ".join((p.extract_text() or "").split()) for p in PdfReader(io.BytesIO(pdf)).pages)


@pytest.mark.parametrize("lang,net,site,headline", [
    ("lt", "suma be PVM", "33bots.lt", "Humanoidinis robotas"),
    ("de", "netto, zzgl. USt.", "33bots.de", "Humanoider Roboter"),
])
def test_offer_pdf_in_client_language(lang, net, site, headline):
    d = offers.normalize(dict(OFFER, language=lang))
    assert d["language"] == lang and d["headline"] == headline
    pdf = offers.render_offer_pdf(d, ("Oliwier Latek", "biuro@example.com", "+370 600 00000"))
    assert pdf.startswith(b"%PDF")
    text = pdf_text(pdf)
    for s in ("Viešbutis Vilnius", "2 300 €", net, site):
        assert s in text, s
    assert "VAT 23%" not in text, "za granicą bez polskiego VAT"


def test_offer_defaults_and_filename():
    assert offers.normalize(dict(OFFER, language=None))["language"] == "lt", "bez języka — język rynku"
    pl = offers.normalize(dict(OFFER, language="pl"))
    assert pl["language"] == "pl" and offers.net_label("pl") == "netto", "polska oferta z CRM LT/DE — bez polskiego VAT"
    assert offers.net_label("en") == "net, excl. VAT"
    assert offers.offer_filename("Müller Straße GmbH") == "Oferta_33bots_Muller_Strasse_GmbH.pdf"
    assert offers.offer_filename("Łódź") == "Oferta_33bots_Lodz.pdf"
    with pytest.raises(offers.OfferError):
        offers.normalize(dict(OFFER, price=""))


# ---------- faktura dla klienta z Litwy ----------

def test_invoice_draft_for_lithuanian_client(app):
    lead = crm.Lead(company="Sąskaita Testas", stage="Wygrany", assigned_to=1, currency="EUR", value_pln=2300,
                    market="lt", contact_email="klientas@example.com", event_date=datetime.utcnow() - timedelta(days=1))
    crm.db.session.add(lead)
    crm.db.session.commit()
    j = crm.ensure_journey(lead)
    crm.db.session.commit()
    f = crm.journey_invoice_draft(j, lead)["fields"]
    assert f["country"] == "LT" and f["vat"] == "np" and f["currency"] == "EUR" and f["net"] == "2300"
    assert f["service"].startswith("Humanoidinio roboto") and "/ Wynajem robota humanoidalnego" in f["service"]
    assert crm._invoice_form_errors(dict(f, name="UAB Testas", nip="LT100001234567", invoice_date=f["invoice_date"],
                                         send="")) is None, "litewski kod VAT nie jest sprawdzany jak polski NIP"
    assert "stawkę VAT" in crm._invoice_form_errors(dict(f, name="UAB Testas", vat="17", send=""))
