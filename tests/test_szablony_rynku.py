"""Wspólne szablony (R3): różnice CRM PL i LT/DE biorą się z ustawień rynku, nie z osobnych plików. Ten sam plik
w CRM PL i LT/DE — Poczta i nowy mail tłumaczą tylko na rynkach z translate_mail (CRM LT/DE), CRM PL ma jedną
kolumnę i wysyła pola subject / body; osobowość robota na karcie leada tylko w CRM z ElevenLabs (robot_panel)."""
import inspect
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


# backend tego CRM: dwujęzyczny (CRM LT/DE — wysyła body_out, szkic Claude’a w dwóch językach) albo jednokolumnowy (PL)
TWO_LANG_BACKEND = "body_out" in inspect.getsource(crm._mail_send_from_form)


@pytest.mark.parametrize("code", sorted(crm.markets.ALL))
def test_compose_sends_fields_the_backend_reads(ctx, monkeypatch, code):
    """Nowy mail otwiera się na KAŻDYM rynku i wysyła dokładnie te pola, które czyta backend tego CRM — także gdy
    serwis dostałby rynek, którego dziś nie ma (np. CRM PL z rynkiem z tłumaczeniem dawał 500: brak lang_names)."""
    box = {"login": "kontakt@szablony.test", "pwd": "x", "host": "imap.szablony.test", "port": 993,
           "label": "Kontakt", "key": "kontakt", "market": code, "user_id": None}
    monkeypatch.setattr(crm, "mail_boxes", lambda c="all": [box])
    monkeypatch.setattr(crm, "current_market", lambda: code)
    r = ctx.get("/crm/poczta/nowa")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'id="mc-form"' in html and 'name="subject"' in html and 'name="body"' in html
    if TWO_LANG_BACKEND:  # piszesz po polsku, klient dostaje body_out / subject_out
        assert 'name="body_out"' in html and 'name="subject_out"' in html and "draft_pl" in html
        assert "/crm/poczta/przetlumacz" in html and "mcTranslate" in html
    else:  # jedna kolumna: wysyłane jest to, co w polu body
        assert "body_out" not in html and "subject_out" not in html and "draft_pl" not in html
        assert "fd.append('draft'," in html and "mcTranslate" not in html and "/crm/poczta/przetlumacz" not in html
    assert "Wysłać mail do:" in html  # zawsze potwierdzenie przed wysyłką


@pytest.mark.parametrize("code", sorted(crm.markets.ALL))
def test_poczta_opens_on_every_market(ctx, monkeypatch, code):
    """Poczta z mailem i cytatem otwiera się na każdym rynku (tłumaczenie tylko tam, gdzie rynek ma translate_mail)."""
    monkeypatch.setattr(crm, "current_market", lambda: code)
    row = _mail(subject="Robot request", lang="en", body_text="Please.\n\nOn Mon, Jan wrote:\n> old message")
    row.market = code
    crm.db.session.commit()
    r = ctx.get(f"/crm/poczta?f=all&m={row.id}")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Please." in html
    assert ("🇵🇱 Po polsku" in html) == bool(crm.markets.get(code).get("translate_mail"))


@pytest.mark.parametrize("code", sorted(crm.markets.MARKETS))
def test_client_form_in_market_language(ctx, code):
    """Formularz /f/<token> w języku rynku leada (CRM PL: tylko dawne leady z Litwy — po litewsku). Bez wysyłania
    formularza: wysłany w CRM LT/DE może sam wysłać wycenę klientowi."""
    lead = crm.Lead(company=f"Formularz {code}", stage="Nowy", assigned_to=1, location="Vilnius", market=code,
                    form_token=f"szablony-{code}-0123456789")
    crm.db.session.add(lead)
    crm.db.session.commit()
    form_code = code if crm.markets.get(code).get("form") else "lt"
    m = crm.markets.get(form_code)
    r = ctx.get(f"/f/{lead.form_token}")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and f'<html lang="{m["html_lang"]}">' in html
    assert m["form"]["h1"] in html and m["form"]["send"] in html and m["form"]["done_h1"] not in html
    with crm.app.test_request_context(f"/f/{lead.form_token}"):
        done = crm._render_lead_form(lead, True)
    assert m["form"]["done_h1"] in done and m["form"]["send"] not in done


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
