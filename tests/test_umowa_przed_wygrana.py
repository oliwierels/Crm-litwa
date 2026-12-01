"""Umowa przed wygraną i wygrana potwierdzona telefonicznie (od 1.12.2026). Ten sam plik w CRM PL i LT/DE.
- z karty leada na Nowy / Oferta można wysłać umowę — lead zostaje na swoim etapie, Customer Journey pamięta umowę,
  a tablica i automaty biorą leada dopiero po przejściu na Wygrany;
- Wygrany można oznaczyć na podstawie potwierdzenia telefonicznego (obok umowy i maila)."""
from datetime import date, timedelta

import pytest

import crm
import sales_rules


@pytest.fixture(scope="module")
def app():
    with crm.app.app_context():
        yield crm.app


@pytest.fixture
def outbox(monkeypatch):
    sent = []

    def fake_send(to, subject, body, name, attachments=None, sender=None, headers=None, cc=None):
        sent.append({"to": to, "subject": subject, "attachments": attachments})
        return None
    fake_send.last_warning = None
    fake_send.last_msgid = None
    monkeypatch.setattr(crm, "_smtp_send", fake_send)
    return sent


def mk(company, stage="Oferta", **kw):
    lead = crm.Lead(company=company, stage=stage, assigned_to=1, value_pln=6000, location="Kraków",
                    contact_email=f"k@{company.lower().replace(' ', '')}.test", **kw)
    crm.db.session.add(lead)
    crm.db.session.commit()
    crm.db.session.add(crm.LeadEventDate(lead_id=lead.id, event_date=date.today() + timedelta(days=30)))
    crm.db.session.commit()
    return lead


def test_phone_confirmation_wins():
    assert "telefon" in sales_rules.WIN_CONFIRMATIONS
    lead = type("L", (), {"stage": "Oferta", "value_pln": 5000})()
    assert not sales_rules.stage_gate(lead, "Wygrany", {"win_confirmation": "telefon"})["message"]
    assert sales_rules.stage_gate(lead, "Wygrany", {})["need"] == ["win_confirmation"]


def test_phone_confirmation_through_crm(app):
    lead = mk("Potwierdził Telefonicznie")
    r = app.test_client().post(f"/crm/leads/{lead.id}/stage", json={"stage": "Wygrany", "win_confirmation": "telefon"})
    assert r.status_code == 200 and r.get_json()["changed"], r.get_json()
    lead = crm.db.session.get(crm.Lead, lead.id)
    assert lead.stage == "Wygrany" and lead.win_confirmation == "telefon"
    assert "Potwierdzenie telefoniczne" in r.get_json()["win_confirmations"].values()


def test_contract_before_win(app, outbox):
    c = app.test_client()
    lead = mk("Umowa Przed Wygraną")
    html = c.get(f"/crm/leads/{lead.id}").get_data(as_text=True)
    assert "openJourneyMail(%d, 'umowa')" % lead.id in html and "Wyślij umowę" in html
    assert 'id="jrModal"' in html, "okno maila z umową już na Ofercie"
    d = c.get(f"/crm/journey/{lead.id}/szkic?rodzaj=umowa")
    assert d.status_code == 200 and d.get_json()["fields"] is not None
    assert c.get(f"/crm/journey/{lead.id}/szkic?rodzaj=baza").status_code == 404, "przed wygraną tylko umowa"
    assert c.post(f"/crm/journey/{lead.id}/umowa.docx", data={}).status_code == 200, "podgląd umowy przed wysyłką"
    r = c.post(f"/crm/journey/{lead.id}/wyslij", data={"rodzaj": "umowa", "to": lead.contact_email,
                                                       "subject": "Umowa", "body": "W załączniku umowa."})
    assert r.status_code == 200 and r.get_json()["ok"], r.get_json()
    assert len(outbox) == 1 and outbox[0]["attachments"], "mail z umową w załączniku"
    lead = crm.db.session.get(crm.Lead, lead.id)
    assert lead.stage == "Oferta", "umowa nie zmienia etapu"
    assert lead.journey.contract_status == "wyslana" and not lead.contract_signed
    assert crm.JourneyDocument.query.filter_by(lead_id=lead.id, kind="umowa_wyslana").count() == 1
    assert "Umowa wysłana — wyślij ponownie" in c.get(f"/crm/leads/{lead.id}").get_data(as_text=True)
    assert lead.id not in {v["lead"].id for v in crm.journey_board_views()}, "tablica Customer Journey dopiero po wygranej"
    # przypomnienie o umowie też przed wygraną; inne kroki Customer Journey — nie
    assert c.get(f"/crm/journey/{lead.id}/szkic?rodzaj=umowa_przypomnienie").status_code == 200
    assert c.post(f"/crm/journey/{lead.id}/wyslij", data={"rodzaj": "opinia", "to": lead.contact_email, "subject": "x",
                                                          "body": "x"}).status_code == 404
    # wygrana: Customer Journey ma już wysłaną umowę (nic nie ginie)
    r = c.post(f"/crm/leads/{lead.id}/stage", json={"stage": "Wygrany", "win_confirmation": "mail"})
    assert r.get_json()["changed"], r.get_json()
    lead = crm.db.session.get(crm.Lead, lead.id)
    assert lead.stage == "Wygrany" and lead.journey.contract_status == "wyslana"
    assert lead.id in {v["lead"].id for v in crm.journey_board_views()}


def test_no_early_contract_for_lost_or_copies(app):
    c = app.test_client()
    lost = mk("Stracony Bez Umowy", stage="Stracony")
    assert not crm.early_contract_ok(lost)
    assert c.get(f"/crm/journey/{lost.id}/szkic?rodzaj=umowa").status_code == 404
    assert "openJourneyMail(%d, 'umowa')" % lost.id not in c.get(f"/crm/leads/{lost.id}").get_data(as_text=True)
    pending = mk("W Poczekalni ClickUp", stage="Nowy", clickup_pending=True)
    assert not crm.early_contract_ok(pending)
    assert crm.early_contract_ok(mk("Nowy Z Umową", stage="Nowy"))
