"""send_offer (konektor, asystent): wysyłka gotowego szkicu oferty z PDF — raz, na właściwy adres, bez prawdziwego SMTP."""
import json
from datetime import datetime, timedelta

import pytest

import crm

USER = crm.USERS_BY_ID[1]
TO = "klient@firma-test.example"


@pytest.fixture(scope="module")
def app():
    with crm.app.app_context():
        yield crm.app


@pytest.fixture
def smtp(app, monkeypatch):
    sent = []

    def fake(to, subject, body, name, attachments=None, sender=None, **kw):
        sent.append({"to": to, "subject": subject, "attachments": attachments, "sender": sender})
        return fake.error
    fake.error = fake.last_warning = fake.last_msgid = None
    monkeypatch.setattr(crm, "_smtp_send", fake)
    yield sent
    crm.SentOffer.query.delete()
    crm.db.session.commit()


def draft(stage="Nowy", to=TO, data=None, sent_at=None):
    lead = crm.Lead(company="Firma Test", stage=stage)
    crm.db.session.add(lead)
    crm.db.session.flush()
    o = crm.SentOffer(lead_id=lead.id, filename="Oferta_33bots_Firma_Test.pdf", pdf=b"%PDF-1.4 test", to_addr=to,
                      subject="Angebot", body="Text", price="2 600 €", sender_id=USER["id"], sent_at=sent_at,
                      data=json.dumps(data or {"offer": {}, "value": 2600, "followup_days": 0}))
    crm.db.session.add(o)
    crm.db.session.commit()
    return o


def send(**inp):
    out, action = crm._assistant_execute("send_offer", inp, USER)
    return json.loads(out), action


def test_sends_pdf_once_and_updates_lead(smtp):
    o = draft()
    out, action = send(offer_id=o.id, to=TO.upper())
    assert out["ok"] and out["sent_to"] == TO and out["attachment"] == o.filename and action
    assert smtp[0]["attachments"] == [(o.filename, b"%PDF-1.4 test", "application/pdf")] and smtp[0]["to"] == TO
    assert o.sent_at and o.lead.stage == "Oferta" and o.lead.value_pln == 2600
    again, _ = send(offer_id=o.id, to=TO, again=True)
    assert "została już wysłana" in again["error"] and len(smtp) == 1, "ta sama oferta nigdy nie wychodzi drugi raz"


def test_wrong_id_address_lost_lead_and_compose_draft(smtp):
    o = draft()
    for inp in ({"offer_id": 999999, "to": TO}, {"offer_id": "abc", "to": TO}, {"to": TO}, {"offer_id": o.id},
                {"offer_id": o.id, "to": "inny@firma-test.example"},
                {"offer_id": draft(stage="Stracony").id, "to": TO},
                {"offer_id": draft(data={"compose": True}).id, "to": TO}):
        assert send(**inp)[0].get("error"), inp
    assert not smtp and o.sent_at is None


def test_second_offer_to_same_address_needs_again(smtp):
    draft(sent_at=datetime.utcnow() - timedelta(hours=2))
    o = draft()
    assert "again=true" in send(offer_id=o.id, to=TO)[0]["error"] and not smtp
    assert send(offer_id=o.id, to=TO, again=True)[0]["ok"] and len(smtp) == 1
    draft(to="dawny@firma-test.example", sent_at=datetime.utcnow() - timedelta(days=3))
    assert send(offer_id=draft(to="dawny@firma-test.example").id, to="dawny@firma-test.example")[0]["ok"]


def test_smtp_error_keeps_draft(smtp):
    o = draft()
    crm._smtp_send.error = "serwer poczty nie odpowiada"
    assert send(offer_id=o.id, to=TO)[0] == {"error": "serwer poczty nie odpowiada"}
    assert o.sent_at is None and o.lead.stage == "Nowy"


def test_connector_lists_tool():
    tool = next(t for t in crm._mcp_tools_payload() if t["name"] == "send_offer")
    assert tool["inputSchema"]["required"] == ["offer_id", "to"]
