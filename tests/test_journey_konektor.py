"""Customer Journey z konektora / asystenta: update_lead zaznacza checklistę po wydarzeniu (faktura wystawiona,
faktura opłacona, prośba o opinię) — to samo, co klik na karcie. Ten sam plik w CRM PL i LT/DE."""
import json
from datetime import date

import pytest

import crm


@pytest.fixture(scope="module")
def app():
    with crm.app.app_context():
        yield crm.app


def _lead(stage):
    lead = crm.Lead(company=f"Faktura {stage} Test", stage=stage, assigned_to=crm.USERS[0]["id"], currency="PLN")
    crm.db.session.add(lead)
    crm.db.session.commit()
    crm.db.session.add(crm.LeadEventDate(lead_id=lead.id, event_date=date(2026, 11, 21)))
    crm.db.session.commit()
    return lead


def _update(inp):
    return json.loads(crm._assistant_execute("update_lead", inp, crm.USERS[0])[0])


def _after(lead):
    j = crm.Journey.query.filter_by(lead_id=lead.id).first()
    return crm._jjson(j.after) if j else None


def test_invoice_paid_from_connector(app):
    lead = _lead("Zrealizowany")
    out = _update({"lead_id": lead.id, "invoice_paid": True})
    assert out["ok"] and out["lead"]["journey_after"] == {"Faktura wystawiona": True, "Faktura opłacona": True,
                                                         "Prośba o opinię wysłana": False}
    assert _after(lead) == {"platnosc": True, "faktura": True}, "opłacona faktura była też wystawiona"
    out = _update({"lead_id": lead.id, "invoice_paid": False})
    assert _after(lead) == {"platnosc": False, "faktura": True}, "cofnięcie odznacza tylko opłatę"
    _update({"lead_id": lead.id, "invoice_paid": True, "review_requested": True})
    j = crm.Journey.query.filter_by(lead_id=lead.id).first()
    assert j.closed, "cała checklista po wydarzeniu — karta zamknięta jak po klikach"
    names = {t["name"]: t for t in crm.ASSISTANT_TOOLS}
    assert {"invoice_issued", "invoice_paid", "review_requested"} <= set(names["update_lead"]["input_schema"]["properties"])


def test_invoice_paid_needs_won_lead(app):
    lead = _lead("Oferta")
    out = _update({"lead_id": lead.id, "invoice_paid": True, "notes": "nie powinno się zapisać"})
    assert "error" in out and "nic nie zostało zmienione" in out["error"]
    crm.db.session.expire_all()
    lead = crm.db.session.get(crm.Lead, lead.id)
    assert (lead.notes or "") != "nie powinno się zapisać" and _after(lead) is None
