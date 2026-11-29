"""Wspólne szablony (R3): różnice CRM PL i LT/DE biorą się z ustawień rynku, nie z osobnych plików. Ten sam plik
w CRM PL i LT/DE — Poczta i nowy mail tłumaczą tylko na rynkach z translate_mail (CRM LT/DE), CRM PL ma jedną
kolumnę i wysyła pola subject / body; osobowość robota na karcie leada tylko w CRM z ElevenLabs (robot_panel)."""
import json
from datetime import date, datetime, timedelta

import pytest

import crm

CODE = crm.markets.DEFAULT
TR = bool(crm.M(CODE).get("translate_mail"))


@pytest.fixture
def ctx(monkeypatch):
    def no_net(*a, **k):
        raise crm.poczta.MailboxError("test: bez sieci")
    monkeypatch.setattr(crm.poczta, "connect", no_net)
    monkeypatch.setattr(crm, "_smtp_send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("bez wysyłki")))
    monkeypatch.setattr(crm, "_ai_client", lambda: object())  # „klucz jest” — strona nie woła AI przy otwieraniu
    with crm.app.app_context():
        yield crm.app.test_client()


def _mail(**kw):
    row = crm.MailMessage(mailbox="kontakt@szablony.test", market=CODE, folder="in", uid=900, date=datetime.utcnow(),
                          from_addr="carl@klient.test", from_name="Carl", to_addrs="kontakt@szablony.test",
                          attachments="[]", seen=True, **kw)
    crm.db.session.add(row)
    crm.db.session.commit()
    return row


def test_poczta_translation_only_on_translate_market(ctx):
    row = _mail(subject="Robot request", subject_pl="Prośba o robota", lang="en", body_pl="Poproszę ofertę.",
                body_text="Please send an offer.\n\nOn Mon, Jan wrote:\n> old message", translated_at=datetime.utcnow())
    html = ctx.get(f"/crm/poczta?f=all&m={row.id}").get_data(as_text=True)
    assert "Please send an offer." in html
    if TR:  # CRM LT/DE: oryginał i obok po polsku, temat po polsku
        assert "🇵🇱 Po polsku" in html and "Poproszę ofertę." in html and "Prośba o robota" in html
        assert "pmTranslate" in html and "crm/poczta/tematy" in html
    else:  # CRM PL: sama treść, temat oryginalny, żadnych wywołań tłumaczenia
        assert "🇵🇱 Po polsku" not in html and "Poproszę ofertę." not in html and "Prośba o robota" not in html
        assert "pmTranslate" not in html and "crm/poczta/tematy" not in html and "tlumacz" not in html
        assert "Wcześniejsza korespondencja (cytat)" in html


def test_compose_fields_match_market_mode(ctx, monkeypatch):
    box = {"login": "kontakt@szablony.test", "pwd": "x", "host": "imap.szablony.test", "port": 993,
           "label": "Kontakt", "key": "kontakt", "market": CODE, "user_id": None}
    monkeypatch.setattr(crm, "mail_boxes", lambda code="all": [box])
    html = ctx.get("/crm/poczta/nowa").get_data(as_text=True)
    assert 'id="mc-form"' in html and 'name="subject"' in html and 'name="body"' in html
    if TR:  # piszesz po polsku, klient dostaje body_out / subject_out
        assert 'name="body_out"' in html and 'name="subject_out"' in html and "draft_pl" in html
        assert "/crm/poczta/przetlumacz" in html and "mcTranslate" in html
    else:  # jedna kolumna: wysyłane jest to, co w polu body
        assert "body_out" not in html and "subject_out" not in html and "draft_pl" not in html
        assert "fd.append('draft'," in html and "mcTranslate" not in html and "/crm/poczta/przetlumacz" not in html
    assert "Wysłać mail do:" in html  # zawsze potwierdzenie przed wysyłką


def test_journey_panel_robot_only_with_robot_panel(ctx):
    lead = crm.Lead(company="Szablony Hotel", stage="Wygrany", assigned_to=1, contact_email="k@szablony.test",
                    contact_phone="600100200", location="Warszawa", value_pln=5000, market=CODE)
    crm.db.session.add(lead)
    crm.db.session.commit()
    crm.set_lead_event_days(lead, [date.today() + timedelta(days=20)], {})
    j = crm.ensure_journey(lead)
    j.contract_fields = json.dumps({"wykonawca": "oliwier"})
    crm.db.session.commit()
    html = ctx.get(f"/crm/leads/{lead.id}").get_data(as_text=True)
    assert "Customer Journey" in html
    assert ("Osobowość robota (ElevenLabs)" in html) == hasattr(crm, "robot_panel")
    assert "Umowa z firmą: <b>Robonova Oliwier Latek</b>" in html  # firma z wysłanej umowy — na każdym rynku
