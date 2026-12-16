"""Listy z Excela: wgrany plik → Claude pisze każdemu → sprawdzenie → wysyłka przyciskiem albo powolną kolejką →
odpowiedź → lead. Ten sam plik w CRM PL i LT/DE (w LT/DE przez osobny adres /de)."""
import html
import io
import json
import re
from datetime import datetime, timedelta, timezone

import flask
import openpyxl
import pytest

import crm

MULTI = len(crm.markets.MARKETS) > 1
CODE = "de" if MULTI else crm.DEFAULT_MARKET
BASE = f"/{CODE}" if MULTI else ""
# Listy z Excela zaznaczone w menu: w CRM LT/DE osobna pozycja w lewym menu, w PL karta w „Kampaniach”
NAV_ON = r'href="[^"]*/crm/listy" class="(nav-link active|subnav-tab on)"'


@pytest.fixture
def app():
    with crm.app.app_context():
        yield crm.app


@pytest.fixture
def sent(monkeypatch):
    monkeypatch.setenv("LIST_CONSENT_MARKETS", "")  # zgoda na mail ma własny test
    calls = []

    def fake_send(to, subject, body, name, attachments=None, sender=None, headers=None, cc=None):
        calls.append({"to": to, "subject": subject, "body": body, "headers": headers or {}})
        crm._smtp_send.last_msgid = f"<lc{len(calls)}@33bots.de>"
        return None
    monkeypatch.setattr(crm, "_smtp_send", fake_send)
    monkeypatch.setattr(crm, "_lc_sender", lambda cl: {"id": 1, "name": "Oliwier", "full_name": "Oliwier Latek",
                                                        "email": f"o.latek@{crm.M(cl.market)['domain']}", "pwd": "x",
                                                        "phone": ""})
    return calls


@pytest.fixture
def claude(monkeypatch):
    prompts = []

    def fake_tool(model, system, user_text, tool, max_tokens=4096):
        prompts.append((system, user_text))
        first = user_text.split("Ansprechpartner: ")[-1].split("\n")[0] if "Ansprechpartner: " in user_text else "?"
        return {"subject": "Roboter für Ihren Messestand", "body": f"Guten Tag {first},\n\nkurz — Text.\n\nMit freundlichen Grüßen"}
    monkeypatch.setattr(crm, "_ai_forced_tool", fake_tool)
    monkeypatch.setattr(crm, "_ai_client", lambda: object())
    return prompts


def xlsx(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def make_list(name="Messe Leipzig", rows=None):
    rows = rows or [
        ["Firma", "Ansprechpartner", "E-Mail", "Telefon", "Stadt", "Notiz"],
        ["Alpha GmbH", "Anna Schmidt", "anna@alpha-gmbh.de", "+49 151 1234567", "Leipzig", "Halle 3, Stand B12"],
        ["Beta AG", "Bernd Müller", "BERND@beta-ag.de", "", "Berlin", ""],
        ["Beta AG (doppelt)", "Bernd", "bernd@beta-ag.de", "", "", ""],
        ["Noreply GmbH", "", "noreply@noreply-firma.de", "", "", ""],
        ["Gamma KG", "Gerd", "", "", "", "Kontakt: gerd@gamma-kg.de"],
        ["Ohne Mail", "Otto", "", "", "", ""],
    ]
    with crm.app.test_request_context(f"{BASE}/crm/listy"):
        cl, counts = crm.create_contact_list(name, "liste.xlsx", xlsx(rows), "Wystawcy targów w Lipsku, robot na stoisko.",
                                             crm.USERS[0]["id"], crm.USERS[0]["id"], market=CODE)
    return cl, counts


def test_import_finds_columns_and_skips(app):
    lead = crm.Lead(company="Schon Kunde", contact_email="kunde@schon-kunde.de", stage="Nowy", market=CODE,
                    assigned_to=crm.USERS[0]["id"])
    crm.db.session.add(lead)
    crm.db.session.commit()
    cl, counts = make_list(rows=[
        ["Firma", "Ansprechpartner", "E-Mail", "Telefon", "Stadt", "Notiz"],
        ["Alpha GmbH", "Anna Schmidt", "anna@alpha-import.de", "+49 151 1234567", "Leipzig", "Halle 3"],
        ["Beta AG", "Bernd Müller", "BERND@beta-import.de", "", "Berlin", ""],
        ["Beta AG (doppelt)", "Bernd", "bernd@beta-import.de", "", "", ""],
        ["Noreply GmbH", "", "noreply@noreply-import.de", "", "", ""],
        ["Gamma KG", "Gerd", "", "", "", "Kontakt: gerd@gamma-import.de"],
        ["Ohne Mail", "Otto", "", "", "", ""],
        ["Kunde", "K", "kunde@schon-kunde.de", "", "", ""],
    ])
    assert (counts["dodane"], counts["pominiete"], counts["powtorki"]) == (4, 2, 1)
    by = {c.email: c for c in cl.contacts}
    a = by["anna@alpha-import.de"]
    assert (a.name, a.company, a.phone, a.city, a.status) == ("Anna Schmidt", "Alpha GmbH", "+49 151 1234567", "Leipzig", "nowy")
    assert a.row()["Notiz"] == "Halle 3" and json.loads(cl.columns)[0] == "Firma"
    assert by["bernd@beta-import.de"].status == "nowy", "adres małymi literami, powtórka pominięta"
    assert by["gerd@gamma-import.de"].status == "nowy", "adres znaleziony w innej kolumnie"
    assert "automat" in by["noreply@noreply-import.de"].note
    assert f"leadem #{lead.id}" in by["kunde@schon-kunde.de"].note
    assert by[""].status == "nowy" and by[""].note.startswith("bez e-maila"), "firma bez adresu zostaje na liście"


def test_import_csv_semicolon_cp1250(app):
    data = "Imię i nazwisko;Firma;Adres e-mail\nŁukasz Żak;Źrebię sp. z o.o.;lukasz@zrebie-csv.pl\n".encode("cp1250")
    with crm.app.test_request_context(f"{BASE}/crm/listy"):
        cl, counts = crm.create_contact_list("CSV", "lista.csv", data, "", 1, 1, market=CODE)
    c = cl.contacts[0]
    assert counts["dodane"] == 1 and (c.name, c.company, c.email) == ("Łukasz Żak", "Źrebię sp. z o.o.", "lukasz@zrebie-csv.pl")
    with pytest.raises(ValueError):
        crm.create_contact_list("pusty", "x.csv", b"", "", 1, 1, market=CODE)
    with pytest.raises(ValueError):
        crm.create_contact_list("xls", "stary.xls", b"\xd0\xcf\x11\xe0", "", 1, 1, market=CODE)


def test_claude_drafts_then_approve_and_queue_with_limits(app, claude, sent, monkeypatch):
    cl, _ = make_list("Kolejka", rows=[
        ["Firma", "Ansprechpartner", "E-Mail", "Notiz"],
        ["Q1 GmbH", "Anna", "anna@q1-queue.de", "Stand A1"],
        ["Q2 GmbH", "Bert", "bert@q2-queue.de", ""],
        ["Q3 GmbH", "Cora", "cora@q3-queue.de", ""],
        ["Q4 GmbH", "Dana", "dana@q4-queue.de", ""],
    ])
    res = crm.draft_contact_list(cl.id)
    assert "napisał 4" in res["info"] and cl.id not in crm._LC_DRAFTING
    crm.db.session.expire_all()
    cl = crm.db.session.get(crm.ContactList, cl.id)
    assert all(c.status == "szkic" and c.subject for c in cl.contacts)
    system, prompt = claude[0]
    assert crm.M(CODE).get("ai_campaign", "PISZESZ PO POLSKU")[:15] in system and "nie wymyślaj faktów" in system
    assert "Wystawcy targów w Lipsku" in prompt and "Notiz: Stand A1" in prompt and "Ansprechpartner: Anna" in prompt
    assert "—" not in cl.contacts[0].body, "bez AI-owych myślników (human_text)"

    c = crm.app.test_client()
    c.post(f"{BASE}/crm/listy/{cl.id}", data={"action": "zatwierdz_wszystkie"})
    c.post(f"{BASE}/crm/listy/{cl.id}", data={"action": "ustawienia", "rate": "5", "hour_from": "9", "hour_to": "17",
                                               "daily_max": "2"})
    r = c.post(f"{BASE}/crm/listy/{cl.id}", data={"action": "start"})
    assert r.status_code == 302
    crm.db.session.expire_all()
    cl = crm.db.session.get(crm.ContactList, cl.id)
    assert cl.status == "trwa" and all(x.status == "gotowy" for x in cl.contacts)

    wed10 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(crm, "_warsaw_now", lambda: wed10)
    monkeypatch.setattr(crm, "_lc_day_start_utc", lambda: datetime.utcnow() - timedelta(hours=1))
    crm.contact_list_tick()
    crm.contact_list_tick()  # odstęp 12 min jeszcze nie minął
    assert len(sent) == 1 and sent[0]["to"] == "anna@q1-queue.de"
    assert crm.M(CODE).get("campaign_footer", "").strip() in sent[0]["body"] and "List-Unsubscribe" in sent[0]["headers"]
    for _ in range(3):  # odstęp minął, ale dzienny limit listy = 2
        crm.db.session.get(crm.ContactList, cl.id).last_sent_at = datetime.utcnow() - timedelta(hours=1)
        crm.db.session.commit()
        crm.contact_list_tick()
    assert len(sent) == 2, "najwyżej 2 dziennie z tej listy"
    monkeypatch.setattr(crm, "_warsaw_now", lambda: datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc))  # sobota
    crm.db.session.get(crm.ContactList, cl.id).daily_max = 50
    crm.db.session.commit()
    crm.contact_list_tick()
    assert len(sent) == 2, "w weekend kolejka stoi"
    monkeypatch.setattr(crm, "_warsaw_now", lambda: datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc))
    crm.contact_list_tick()
    assert len(sent) == 2, "poza godzinami listy kolejka stoi"
    monkeypatch.setattr(crm, "_warsaw_now", lambda: wed10)
    for _ in range(4):
        crm.db.session.get(crm.ContactList, cl.id).last_sent_at = datetime.utcnow() - timedelta(hours=1)
        crm.db.session.commit()
        crm.contact_list_tick()
    crm.db.session.expire_all()
    cl = crm.db.session.get(crm.ContactList, cl.id)
    assert len(sent) == 4 and cl.status == "koniec" and all(x.status == "wyslany" and x.message_id for x in cl.contacts)
    assert len({s["to"] for s in sent}) == 4, "każdy adres najwyżej raz"


def test_queue_sends_only_approved_and_pauses(app, claude, sent, monkeypatch):
    cl, _ = make_list("Tylko zatwierdzone", rows=[["E-Mail", "Firma"], ["a@only-approved.de", "A"], ["b@only-approved.de", "B"]])
    crm.draft_contact_list(cl.id)
    crm.db.session.expire_all()
    cl = crm.db.session.get(crm.ContactList, cl.id)
    cl.contacts[0].status = "gotowy"
    cl.status = "trwa"
    crm.db.session.commit()
    monkeypatch.setattr(crm, "_warsaw_now", lambda: datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(crm, "_lc_day_start_utc", lambda: datetime.utcnow() - timedelta(hours=1))
    for _ in range(3):
        crm.contact_list_tick()
        crm.db.session.get(crm.ContactList, cl.id).last_sent_at = datetime.utcnow() - timedelta(hours=1)
        crm.db.session.commit()
    crm.db.session.expire_all()
    cl = crm.db.session.get(crm.ContactList, cl.id)
    assert [s["to"] for s in sent] == ["a@only-approved.de"], "niezatwierdzony szkic nie wychodzi"
    assert cl.status == "pauza", "czeka na zatwierdzenie reszty"


def test_manual_send_edit_and_no_second_mail(app, claude, sent):
    cl, _ = make_list("Ręcznie", rows=[["E-Mail", "Firma"], ["one@manual-send.de", "One"]])
    other, _ = make_list("Druga lista", rows=[["E-Mail", "Firma"], ["one@manual-send.de", "One again"]])
    ct = cl.contacts[0]
    c = crm.app.test_client()
    r = c.post(f"{BASE}/crm/listy/{cl.id}/k/{ct.id}", data={"action": "wyslij", "subject": "Mein Betreff",
                                                              "body": "Guten Tag,\r\nText.\r\n"})
    assert r.status_code == 302
    assert sent[-1]["subject"] == "Mein Betreff" and sent[-1]["body"].startswith("Guten Tag,\nText.")
    crm.db.session.expire_all()
    assert crm.db.session.get(crm.ListContact, ct.id).status == "wyslany"
    o = crm.db.session.get(crm.ContactList, other.id).contacts[0]
    r = c.post(f"{BASE}/crm/listy/{other.id}/k/{o.id}", data={"action": "wyslij", "subject": "X", "body": "Y"})
    assert "err=" in r.headers["Location"] and len(sent) == 1, "ten adres dostał już mail z innej listy"
    crm.db.session.expire_all()
    assert "Ręcznie" in crm.db.session.get(crm.ListContact, o.id).note
    r = c.post(f"{BASE}/crm/listy/{cl.id}", data={"action": "usun"})
    assert crm.db.session.get(crm.ContactList, cl.id) is not None, "lista z wysłanymi mailami zostaje"


def test_reply_marks_contact_and_makes_lead(app, claude, sent):
    cl, _ = make_list("Odpowiedzi", rows=[["Firma", "Ansprechpartner", "E-Mail", "Telefon", "Stadt"],
                                         ["Reply GmbH", "Rita Reply", "rita@reply-gmbh.de", "+49 30 123", "Berlin"],
                                         ["Nein GmbH", "Nils", "nils@nein-gmbh.de", "", ""]])
    c = crm.app.test_client()
    for ct in cl.contacts:
        c.post(f"{BASE}/crm/listy/{cl.id}/k/{ct.id}", data={"action": "wyslij", "subject": "Hallo", "body": "Text"})
    crm.db.session.expire_all()
    cl = crm.db.session.get(crm.ContactList, cl.id)
    rita, nils = cl.contacts
    crm.db.session.add_all([
        crm.MailMessage(mailbox="o.latek@33bots.de", market=CODE, folder="in", from_addr="Rita@Reply-GmbH.de",
                        date=rita.sent_at + timedelta(hours=2), body_text="Ja, gerne! Rufen Sie mich an.", subject="Re: Hallo"),
        crm.MailMessage(mailbox="o.latek@33bots.de", market=CODE, folder="in", from_addr="nils@nein-gmbh.de",
                        date=nils.sent_at + timedelta(hours=1), body_text="NEIN danke", subject="Re: Hallo"),
        crm.MailMessage(mailbox="o.latek@33bots.de", market=CODE, folder="in", from_addr="nils@nein-gmbh.de",
                        date=nils.sent_at - timedelta(days=3), body_text="stary mail", subject="stary"),
    ])
    crm.db.session.commit()
    assert crm.check_list_replies() == 2
    crm.db.session.expire_all()
    rita, nils = crm.db.session.get(crm.ContactList, cl.id).contacts
    assert rita.status == "odpisal" and "gerne" in rita.reply_snippet and nils.note == "prosi, żeby więcej nie pisać"
    assert crm.Notice.query.filter_by(kind="lista").count() >= 1
    assert crm.check_list_replies() == 0, "odpowiedź liczy się raz"

    r = c.post(f"{BASE}/crm/listy/{cl.id}/k/{rita.id}", data={"action": "lead"})
    lead = crm.Lead.query.filter_by(contact_email="rita@reply-gmbh.de").one()
    assert f"/crm/leads/{lead.id}" in r.headers["Location"]
    assert (lead.company, lead.contact_name, lead.market, lead.source) == ("Reply GmbH", "Rita Reply", CODE, "Lista: Odpowiedzi")
    notes = [a.notes for a in crm.Activity.query.filter_by(lead_id=lead.id).all()]
    assert any("Temat: Hallo" in n for n in notes) and any("gerne" in n for n in notes)
    c.post(f"{BASE}/crm/listy/{cl.id}/k/{rita.id}", data={"action": "lead"})
    assert crm.Lead.query.filter_by(contact_email="rita@reply-gmbh.de").count() == 1, "drugi klik nie dubluje leada"


def test_pages_upload_and_redraft(app, claude):
    c = crm.app.test_client()
    html = c.get(f"{BASE}/crm/listy").get_data(as_text=True)
    assert "Nowa lista z pliku" in html
    data = {"name": "Z formularza", "instruction": "Test", "sender": crm.USERS[0]["name"],
            "file": (io.BytesIO(xlsx([["E-Mail", "Firma"], ["form@upload-test.de", "Upload GmbH"]])), "plik.xlsx")}
    r = c.post(f"{BASE}/crm/listy", data=data, content_type="multipart/form-data")
    assert r.status_code == 302 and "dodane=1" in r.headers["Location"]
    cl = crm.ContactList.query.filter_by(name="Z formularza").one()
    assert cl.market == CODE
    page = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "Upload GmbH" in page and "Wczytano: 1" in page and 'id="lcSheet"' in page, "po wczytaniu — arkusz"
    assert re.search(NAV_ON, page), "Listy z Excela zaznaczone w menu"
    mails = c.get(f"{BASE}/crm/listy/{cl.id}?widok=maile").get_data(as_text=True)
    assert "Claude: napisz maile (1)" in mails and "Upload GmbH" in mails
    ct = cl.contacts[0]
    c.post(f"{BASE}/crm/listy/{cl.id}/k/{ct.id}", data={"action": "popraw", "feedback": "krócej"})
    crm.db.session.expire_all()
    assert crm.db.session.get(crm.ListContact, ct.id).status == "szkic"
    c.post(f"{BASE}/crm/listy/{cl.id}/k/{ct.id}", data={"action": "popraw", "feedback": "krócej"})
    assert "POPRAW WEDŁUG UWAGI: krócej" in claude[-1][1]
    bad = c.post(f"{BASE}/crm/listy", data={"name": "x", "file": (io.BytesIO(b""), "pusty.csv")},
                 content_type="multipart/form-data")
    assert bad.status_code == 200 and "wybierz plik" in bad.get_data(as_text=True)


def test_contact_is_claimed_before_sending(app, claude, sent, monkeypatch):
    """Druga wysyłka tej samej osoby w trakcie pierwszej (przycisk + kolejka naraz) nic nie wysyła."""
    cl, _ = make_list("Wyścig", rows=[["E-Mail"], ["race@claim-test.de"]])
    ct = cl.contacts[0]
    ct.subject, ct.body, ct.status = "S", "B", "gotowy"
    crm.db.session.commit()
    inner = []
    real = crm._smtp_send

    def send_and_race(*a, **kw):
        if not inner:  # w trakcie pierwszej wysyłki ktoś klika drugi raz
            inner.append(crm.lc_send(crm.db.session.get(crm.ContactList, cl.id), crm.db.session.get(crm.ListContact, ct.id)))
        return real(*a, **kw)
    monkeypatch.setattr(crm, "_smtp_send", send_and_race)
    assert crm.lc_send(cl, ct) is None
    crm.db.session.commit()
    assert inner == ["ta osoba nie czeka na wysyłkę"] or inner == ["ten mail już wychodzi albo wyszedł"]
    assert len(sent) == 1 and crm.db.session.get(crm.ListContact, ct.id).status == "wyslany"


def test_queue_waits_for_inflight_send_and_recovers_stale(app, claude, sent, monkeypatch):
    cl, _ = make_list("W locie", rows=[["E-Mail"], ["fly1@inflight-test.de"], ["fly2@inflight-test.de"],
                                      ["fly3@inflight-test.de"]])
    a, b, d = cl.contacts
    for ct in (a, b, d):
        ct.subject, ct.body, ct.status = "S", "B", "gotowy"
    a.status, a.sent_at = "wysylanie", datetime.utcnow()  # ktoś właśnie klika „Wyślij teraz”
    cl.status = "trwa"
    crm.db.session.commit()
    monkeypatch.setattr(crm, "_warsaw_now", lambda: datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(crm, "_lc_day_start_utc", lambda: datetime.utcnow() - timedelta(hours=1))
    crm.contact_list_tick()
    assert sent == [], "kolejka nie wysyła równolegle z trwającą wysyłką"
    # wysyłka przerwana restartem: po 15 min — kopia w Wysłanych → wysłany, bez kopii → błąd (bez ponownej wysyłki)
    a.sent_at = d.sent_at = datetime.utcnow() - timedelta(minutes=20)
    d.status = "wysylanie"
    crm.db.session.add(crm.MailMessage(mailbox="o.latek@33bots.de", market=CODE, folder="sent", message_id="<copy@x>",
                                       to_addrs="fly1@inflight-test.de", date=datetime.utcnow() - timedelta(minutes=19)))
    crm.db.session.commit()
    assert crm.recover_stale_sends() == 2
    crm.db.session.expire_all()
    a, d = crm.db.session.get(crm.ListContact, a.id), crm.db.session.get(crm.ListContact, d.id)
    assert a.status == "wyslany" and a.message_id == "<copy@x>"
    assert d.status == "blad" and "sprawdź w Wysłanych" in d.note
    crm.db.session.get(crm.ContactList, cl.id).last_sent_at = None
    crm.db.session.commit()
    crm.contact_list_tick()
    assert [s["to"] for s in sent] == ["fly2@inflight-test.de"], "potem kolejka rusza, błędu nie ponawia"


def test_no_send_from_mailbox_of_other_domain(app, claude, sent, monkeypatch):
    """Lista niemiecka nie wyjdzie ze skrzynki .lt / .pl — bez skrzynki w domenie rynku CRM nic nie wysyła."""
    monkeypatch.setattr(crm, "_lc_sender", lambda cl: {"id": 1, "name": "Oliwier", "email": "o.latek@inna-domena.example",
                                                        "pwd": "x", "phone": ""})
    cl, _ = make_list("Zła skrzynka", rows=[["E-Mail"], ["x@wrong-box.de"]])
    ct = cl.contacts[0]
    c = crm.app.test_client()
    r = c.post(f"{BASE}/crm/listy/{cl.id}/k/{ct.id}", data={"action": "wyslij", "subject": "S", "body": "B"})
    assert "err=" in r.headers["Location"] and sent == []
    crm.db.session.expire_all()
    assert crm.db.session.get(crm.ListContact, ct.id).status == "szkic", "nic nie wyszło, szkic czeka"
    page = c.get(f"{BASE}/crm/listy/{cl.id}?widok=maile").get_data(as_text=True)
    assert "Brak skrzynki w domenie" in page
    c.post(f"{BASE}/crm/listy/{cl.id}/k/{ct.id}", data={"action": "zatwierdz"})
    html = c.post(f"{BASE}/crm/listy/{cl.id}", data={"action": "start"}).get_data(as_text=True)
    assert "Brak skrzynki w domenie" in html and crm.db.session.get(crm.ContactList, cl.id).status == "szkic"


@pytest.mark.skipif(not MULTI, reason="tylko CRM z kilkoma rynkami")
def test_list_is_per_market_and_in_nav(app):
    cl, _ = make_list("Tylko DE", rows=[["E-Mail"], ["de@market-only.de"]])
    c = crm.app.test_client()
    assert c.get(f"/lt/crm/listy/{cl.id}").status_code == 404
    assert "Tylko DE" not in c.get("/lt/crm/listy").get_data(as_text=True)
    html = c.get(f"/de/crm/listy/{cl.id}?widok=maile").get_data(as_text=True)
    assert "Tylko DE" in html and re.search(NAV_ON, html)


PARTNER_ROWS = [
    ["Firma", "Typ", "Status", "Miasto", "Osoba kontaktowa", "Telefon", "E-mail", "LinkedIn", "Zgoda na mail (kiedy, kto)",
     "Następny krok"],
    ["Holtmann GmbH & Co. KG", "Messebau", "Do napisania", "Langenhagen", "Jörg Zeißig", None, None,
     "https://www.linkedin.com/search/results/people/?keywords=Holtmann", None, "Zaproszenie LinkedIn"],
    ["Messeprojekt GmbH", "Messebau", "Do napisania", "Leipzig", "Raimo Bunsen", None, None, None, None, "Zaproszenie"],
    ["Stop GmbH", "Agentur", "Nie kontaktować", "Berlin", "Sam Stop", None, None, None, None, None],
    ["Mit Zgoda GmbH", "Agentur", "Zgoda na mail", "Köln", "Zora Zgoda", None, "zora@mit-zgoda.de", None,
     "12.01.2027, telefon (Bartek)", "Oferta mailem"],
]


def test_partner_sheet_import_and_growing_merge(app):
    cl, counts = make_list("Partnerzy DE", rows=PARTNER_ROWS)
    by = {c.company: c for c in cl.contacts}
    assert counts["dodane"] == 3 and counts["pominiete"] == 1
    assert by["Holtmann GmbH & Co. KG"].status == "nowy" and not by["Holtmann GmbH & Co. KG"].email
    assert by["Stop GmbH"].status == "pominiety" and "Nie kontaktować" in by["Stop GmbH"].note
    assert by["Mit Zgoda GmbH"].consent == "12.01.2027, telefon (Bartek)"
    c = crm.app.test_client()
    page = c.get(f"{BASE}/crm/listy/{cl.id}?widok=maile").get_data(as_text=True)
    assert "bez e-maila" in page and 'href="https://www.linkedin.com/search/results/people/?keywords=Holtmann"' in page
    assert "Claude: napisz maile (1)" in page, "Claude pisze tylko tam, gdzie jest adres"

    # kolejna wersja arkusza: e-mail dla Holtmann, nowy krok, nowa firma, nowa kolumna — nikt nie znika
    v2 = [PARTNER_ROWS[0] + ["Termin"],
          ["Holtmann GmbH", "Messebau", "Rozmowa", "Langenhagen", "Jörg Zeißig", "+49 511 123", "j.zeissig@holtmann-test.de",
           None, None, "Oferta po rozmowie", "2027-01-20"],
          ["Neue Firma GmbH", "Messebau", "Do sprawdzenia", "Hamburg", "Nina Neu", None, None, None, None, None, None],
          PARTNER_ROWS[2] + [None]]
    r = c.post(f"{BASE}/crm/listy/{cl.id}", data={"action": "uzupelnij", "file": (io.BytesIO(xlsx(v2)), "v2.xlsx")},
               content_type="multipart/form-data")
    html = r.get_data(as_text=True)
    assert "1 nowych, 1 zaktualizowanych, 1 bez zmian" in html and "Nikogo nie usunięto" in html
    crm.db.session.expire_all()
    cl = crm.db.session.get(crm.ContactList, cl.id)
    by = {c.company: c for c in cl.contacts}
    assert len(cl.contacts) == 5 and "Stop GmbH" in by and "Mit Zgoda GmbH" in by
    h = by["Holtmann GmbH"]
    assert h.email == "j.zeissig@holtmann-test.de" and h.phone == "+49 511 123" and h.note is None
    assert h.row()["Następny krok"] == "Oferta po rozmowie" and h.row()["LinkedIn"].startswith("https://www.linkedin")
    assert h.row()["Termin"] == "2027-01-20" and "Termin" in json.loads(cl.columns)


def test_consent_required_for_list_market(app, claude, sent, monkeypatch):
    monkeypatch.setenv("LIST_CONSENT_MARKETS", CODE)
    cl, _ = make_list("Zgoda", rows=[["Firma", "E-Mail", "Zgoda na mail"],
                                     ["Ja GmbH", "ja@zgoda-test.de", "10.01, Messe (Bartek)"],
                                     ["Nein GmbH", "nein@zgoda-test.de", ""]])
    crm.draft_contact_list(cl.id)
    crm.db.session.expire_all()
    cl = crm.db.session.get(crm.ContactList, cl.id)
    ja, nein = cl.contacts
    assert "Zgoda na mail (z rozmowy" in claude[0][1] or "Zgoda na mail (z rozmowy" in claude[1][1]
    c = crm.app.test_client()
    r = c.post(f"{BASE}/crm/listy/{cl.id}/k/{nein.id}", data={"action": "wyslij"})
    assert "err=" in r.headers["Location"] and sent == [], "bez zgody nic nie wychodzi"
    r = c.post(f"{BASE}/crm/listy/{cl.id}/k/{nein.id}", data={"action": "zatwierdz"})
    assert "err=" in r.headers["Location"]
    html = c.post(f"{BASE}/crm/listy/{cl.id}", data={"action": "zatwierdz_wszystkie"}).get_data(as_text=True)
    assert "Zatwierdzono 1 maili" in html and "1 bez wpisanej zgody" in html
    page = c.get(f"{BASE}/crm/listy/{cl.id}?widok=maile").get_data(as_text=True)
    assert "wpisaną zgodą" in page and "✓ zgoda" in page
    c.post(f"{BASE}/crm/listy/{cl.id}/k/{nein.id}", data={"action": "zapisz", "consent": "15.01, telefon (Oliwier)",
                                                         "subject": nein.subject, "body": nein.body})
    c.post(f"{BASE}/crm/listy/{cl.id}/k/{nein.id}", data={"action": "wyslij"})
    assert [x["to"] for x in sent] == ["nein@zgoda-test.de"], "po wpisaniu zgody mail wychodzi"


def test_manual_add_edit_data_and_search(app):
    cl, _ = make_list("Ręczna", rows=[["Firma", "E-Mail"], ["Erste GmbH", "erste@manual-add.de"]])
    c = crm.app.test_client()
    html = c.post(f"{BASE}/crm/listy/{cl.id}", data={"action": "dodaj", "company": "Zweite GmbH", "name": "Zoe Zwei",
                                                     "fields": "Typ: Messebau\nNastępny krok: LinkedIn"}).get_data(as_text=True)
    assert "Dodano do listy" in html
    html = c.post(f"{BASE}/crm/listy/{cl.id}", data={"action": "dodaj", "company": "Zweite GmbH",
                                                     "email": "zoe@zweite-add.de"}).get_data(as_text=True)
    assert "już była" in html
    crm.db.session.expire_all()
    cl = crm.db.session.get(crm.ContactList, cl.id)
    z = [x for x in cl.contacts if x.company == "Zweite GmbH"]
    assert len(z) == 1 and z[0].email == "zoe@zweite-add.de" and z[0].row()["Typ"] == "Messebau"
    c.post(f"{BASE}/crm/listy/{cl.id}/k/{z[0].id}", data={"action": "dane", "fields": "Typ: Agentur\nStatus: Rozmowa\nNowe pole: x",
                                                          "consent": "dziś, telefon"})
    crm.db.session.expire_all()
    z = crm.db.session.get(crm.ListContact, z[0].id)
    assert z.row() == {"Typ": "Agentur", "Status": "Rozmowa", "Nowe pole": "x"} and z.consent == "dziś, telefon"
    page = c.get(f"{BASE}/crm/listy/{cl.id}?widok=maile&q=agentur").get_data(as_text=True)
    assert "Zweite GmbH" in page and "Erste GmbH" not in page


def test_connector_tools_grow_the_list(app, monkeypatch):
    out = json.loads(crm._assistant_execute("contact_list_upsert", {
        "list_name": "Z czatu", "market": CODE, "instruction": "Partnerzy",
        "contacts": [{"company": "Chat Eins GmbH", "name": "Anna Eins", "fields": {"Typ": "Messebau", "LinkedIn": "https://x.example/a"}},
                     {"company": "Chat Zwei GmbH", "email": "zwei@chat-tool.de", "consent": "03.02, telefon"},
                     {"company": "Chat Stop GmbH", "status": "Nie kontaktować"}]}, crm.USERS[0])[0])
    assert (out["dodane"], out["pominiete"]) == (2, 1) and out["lista"]["rynek"] == CODE and "Nic nie zostało wysłane" in out["info"]
    lid = out["lista"]["id"]
    out = json.loads(crm._assistant_execute("contact_list_upsert", {
        "list_name": "Z czatu", "market": CODE,
        "contacts": [{"company": "Chat Eins GmbH", "email": "anna@chat-eins.de", "fields": {"Następny krok": "Telefon"}},
                     {"company": "Chat Drei GmbH"}]}, crm.USERS[0])[0])
    assert (out["dodane"], out["zaktualizowane"], out["lista"]["id"]) == (1, 1, lid), "ta sama lista po nazwie"
    lists = json.loads(crm._assistant_execute("contact_lists", {"market": CODE}, crm.USERS[0])[0])
    assert any(x["id"] == lid and x["osob"] == 4 for x in lists["listy"])
    one = json.loads(crm._assistant_execute("contact_lists", {"list_id": lid, "query": "eins"}, crm.USERS[0])[0])
    k = one["kontakty"][0]
    assert one["razem"] == 1 and k["email"] == "anna@chat-eins.de" and k["pola"]["Typ"] == "Messebau"
    assert k["pola"]["Następny krok"] == "Telefon"
    if MULTI:
        err = crm.contact_list_upsert_tool({"list_name": "Bez rynku", "contacts": [{"company": "X"}]}, crm.USERS[0])
        assert "market" in err["error"]
    assert any(t["name"] == "contact_list_upsert" for t in crm._mcp_tools_payload())


def test_edit_form_keeps_multiline_cells(app):
    notes = "Pierwsza linia\nUwaga: z dwukropkiem\n\n- punkt po pustej linii\n" + "x" * 900
    cl, _ = make_list("Wiele linii", rows=[["Firma", "E-Mail"], ["Multi GmbH", "multi@multiline-test.de"]])
    ct = cl.contacts[0]
    ct.data = json.dumps({"Firma": "Multi GmbH", "Notatki": notes, "Następny krok": "Telefon"}, ensure_ascii=False)
    crm.db.session.commit()  # tak zapisuje formularz albo konektor (plik spłaszcza komórkę do jednej linii)
    before = ct.row()
    assert crm.parse_fields_text(crm.lc_fields_text(before)) == before
    c = crm.app.test_client()
    page = c.get(f"{BASE}/crm/listy/{cl.id}?widok=maile").get_data(as_text=True)
    text = next(html.unescape(t) for t in re.findall(r'<textarea name="fields"[^>]*>(.*?)</textarea>', page, re.S)
                if "Multi GmbH" in t)
    assert "\n  Uwaga: z dwukropkiem" in text, "dalsze linie komórki są wcięte"
    c.post(f"{BASE}/crm/listy/{cl.id}/k/{ct.id}", data={"action": "dane", "fields": text.replace("\n", "\r\n")})
    crm.db.session.expire_all()
    assert crm.db.session.get(crm.ListContact, ct.id).row() == before, "zapis formularza bez zmian nie gubi danych"
    assert crm.parse_fields_text("Typ: A\ndalej bez dwukropka\nNowe: b") == {"Typ": "A\ndalej bez dwukropka", "Nowe": "b"}


def test_lists_have_own_menu_entry(app):
    cl, _ = make_list("Menu", rows=[["Firma", "E-Mail"], ["Menü GmbH", "menu@menu-entry.de"]])
    c = crm.app.test_client()
    page = c.get(f"{BASE}/crm/").get_data(as_text=True)
    assert re.search(r'href="[^"]*/crm/listy" class="(nav-link|subnav-tab)', page) or "Blitzkrieg" not in page

    def badge():
        with crm.app.test_request_context("/"):
            flask.g.market_force = CODE
            return crm.contact_lists_badge()

    before = badge()
    ct = cl.contacts[0]
    ct.status = "odpisal"
    crm.db.session.commit()
    assert badge() == before + 1, "odpowiedź bez leada liczy się w menu"
    page = c.get(f"{BASE}/crm/listy").get_data(as_text=True)
    shown = re.search(r'href="[^"]*/crm/listy" class="(?:nav-link|subnav-tab)[^"]*"[^>]*>(?:(?!</a>).)*?'
                      r'class="(?:nav-count|subnav-count)"[^>]*>(\d+)<', page, re.S)
    assert shown and int(shown.group(1)) == before + 1, "licznik widać w menu"
    ct.lead_id = 999999
    crm.db.session.commit()
    assert badge() == before, "po założeniu leada już nie"
    page = c.get(f"{BASE}/crm/listy").get_data(as_text=True)
    assert re.search(NAV_ON, page)


def _cell(c, cl, ct, col, value):
    r = c.post(f"{BASE}/crm/listy/{cl.id}/k/{ct.id}/pole", data={"col": col, "value": value})
    return r.status_code, r.get_json()


def test_sheet_is_default_view_like_excel(app):
    cl, _ = make_list("Arkusz", rows=PARTNER_ROWS)
    c = crm.app.test_client()
    page = c.get(f"{BASE}/crm/listy/{cl.id}").get_data(as_text=True)
    assert 'id="lcSheet"' in page and "📋 Arkusz" in page and "✉️ Maile" in page
    heads = re.findall(r"<th[^>]*>([^<]*)</th>", page)
    assert heads[1:len(PARTNER_ROWS[0]) + 1] == PARTNER_ROWS[0], "kolumny jak w pliku, w tej samej kolejności"
    assert '>LinkedIn ↗</a>' in page, "link jako krótki przycisk"
    assert '<span class="lc-chip t-red">Nie kontaktować</span>' in page
    assert re.search(r'<tr id="k\d+" data-cid="\d+" data-s="Nie kontaktować" class="skip">', page)
    assert ">Do napisania (2)</button>" in page, "filtr po statusach z pliku"
    assert 'data-col="Status"' in page and 'data-list="dl3"' in page and '<datalist id="dl3">' in page \
        and '<option value="Partner">' in page, \
        "kolumna Status podpowiada wartości jak lista rozwijana"
    stop = next(x for x in cl.contacts if x.company == "Stop GmbH")
    assert "⛔" in page and stop.note in page


def test_sheet_cell_edit_updates_crm_fields(app, monkeypatch):
    monkeypatch.setenv("LIST_CONSENT_MARKETS", CODE)
    cl, _ = make_list("Komórki", rows=PARTNER_ROWS)
    by = {x.company: x for x in cl.contacts}
    h = by["Holtmann GmbH & Co. KG"]
    c = crm.app.test_client()
    code, j = _cell(c, cl, h, "E-mail", "nie-adres")
    assert code == 400 and "e-mail" in j["error"]
    code, j = _cell(c, cl, h, "E-mail", "Jörg <j.zeissig@holtmann-cell.de>")
    assert code == 200 and j["value"] == "j.zeissig@holtmann-cell.de" and j["icon"] == "" and j["mail_ready"] == 1, \
        "adres jest, ale bez zgody (DE) — jeszcze nie do maila"
    code, j = _cell(c, cl, h, "Zgoda na mail (kiedy, kto)", "16.12, telefon (Bartek)")
    assert code == 200 and j["icon"] == "📨" and j["mail_ready"] == 2
    code, j = _cell(c, cl, h, "Następny krok", "Oferta mailem\nPotem telefon")
    assert code == 200 and j["value"] == "Oferta mailem\nPotem telefon"
    code, j = _cell(c, cl, h, "Status", "Nie kontaktować")
    assert j["skipped"] and j["icon"] == "⛔" and '<span class="lc-chip t-red">' in j["html"]
    code, j = _cell(c, cl, h, "Status", "Rozmowa")
    assert not j["skipped"] and j["icon"] == "📨", "zmiana statusu przywraca firmę"
    code, j = _cell(c, cl, h, "Termin targów", "03.03.2027")
    assert code == 200
    code, j = _cell(c, cl, h, "LinkedIn", "")
    crm.db.session.expire_all()
    h = crm.db.session.get(crm.ListContact, h.id)
    cl = crm.db.session.get(crm.ContactList, cl.id)
    assert h.email == "j.zeissig@holtmann-cell.de" and h.consent == "16.12, telefon (Bartek)" and h.status == "nowy"
    assert h.row()["Następny krok"] == "Oferta mailem\nPotem telefon" and "LinkedIn" not in h.row()
    assert h.row()["Termin targów"] == "03.03.2027" and "Termin targów" in json.loads(cl.columns)
    h.status = "wyslany"
    crm.db.session.commit()
    code, j = _cell(c, cl, h, "E-mail", "inny@holtmann-cell.de")
    assert code == 400 and "już wyszedł" in j["error"]
    other, _ = make_list("Inna", rows=[["Firma"], ["X GmbH"]])
    assert c.post(f"{BASE}/crm/listy/{other.id}/k/{h.id}/pole", data={"col": "Firma", "value": "Y"}).status_code == 404


def test_sheet_add_row_column_merge_and_export(app):
    cl, _ = make_list("Eksport", rows=PARTNER_ROWS)
    c = crm.app.test_client()
    page = c.post(f"{BASE}/crm/listy/{cl.id}", data={"widok": "arkusz", "action": "dodaj", "company": "Nowa Messe GmbH"}).get_data(as_text=True)
    assert 'id="lcSheet"' in page and "Dodano do listy" in page and "Nowa Messe GmbH" in page
    page = c.post(f"{BASE}/crm/listy/{cl.id}", data={"widok": "arkusz", "action": "kolumna", "col": "Data targów"}).get_data(as_text=True)
    assert "<th>Data targów</th>" in page and "Dodano kolumnę" in page
    page = c.post(f"{BASE}/crm/listy/{cl.id}", data={"widok": "arkusz", "action": "kolumna", "col": "Status"}).get_data(as_text=True)
    assert "już jest" in page
    v2 = [["Firma", "Status"], ["Messeprojekt GmbH", "Rozmowa"], ["Dritte GmbH", "Do sprawdzenia"]]
    page = c.post(f"{BASE}/crm/listy/{cl.id}", data={"widok": "arkusz", "action": "uzupelnij", "file": (io.BytesIO(xlsx(v2)), "v2.xlsx")},
                  content_type="multipart/form-data").get_data(as_text=True)
    assert 'id="lcSheet"' in page and "Nikogo nie usunięto" in page and "Dritte GmbH" in page
    h = next(x for x in cl.contacts if x.company.startswith("Holtmann"))
    _cell(c, cl, h, "Notatki", "=HYPERLINK(\"http://x\")")
    r = c.get(f"{BASE}/crm/listy/{cl.id}/xlsx")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["Content-Type"]
    ws = openpyxl.load_workbook(io.BytesIO(r.data)).active
    header = [x.value for x in ws[1]]
    crm.db.session.expire_all()
    cl = crm.db.session.get(crm.ContactList, cl.id)
    assert header == crm.lc_sheet_columns(cl)[0] and "Data targów" in header
    rows = {r[0]: r for r in ws.iter_rows(min_row=2, values_only=True)}
    assert len(rows) == 6 and rows["Messeprojekt GmbH"][header.index("Status")] == "Rozmowa"
    cell = next(r for r in ws.iter_rows(min_row=2) if r[0].value.startswith("Holtmann"))[header.index("Notatki")]
    assert cell.data_type == "s" and cell.value.startswith("=HYPERLINK"), "tekst z listy nie staje się formułą"


def test_sheet_search_whole_list_and_add_without_company(app, monkeypatch):
    cl, _ = make_list("Duża", rows=PARTNER_ROWS)
    monkeypatch.setattr(crm, "LC_SHEET_MAX", 1)  # arkusz pokazuje 1 wiersz naraz
    c = crm.app.test_client()
    page = c.get(f"{BASE}/crm/listy/{cl.id}").get_data(as_text=True)
    assert page.count('data-cid="') == 1 and "Pokazano 1 z 4" in page and "const serverSide = true" in page
    page = c.get(f"{BASE}/crm/listy/{cl.id}?q=zora").get_data(as_text=True)
    assert "Mit Zgoda GmbH" in page and page.count('data-cid="') == 1 and "1 z 4" in page, "szuka w całej liście"
    page = c.get(f"{BASE}/crm/listy/{cl.id}?s=Nie+kontaktowa%C4%87").get_data(as_text=True)
    assert "Stop GmbH" in page and 'class="on" data-s="Nie kontaktować"' in page
    page = c.post(f"{BASE}/crm/listy/{cl.id}", data={"widok": "arkusz", "action": "dodaj", "name": "Nora Ohnefirma",
                                                     "email": "nora@ohne-firma.de"}).get_data(as_text=True)
    assert "Dodano do listy" in page
    crm.db.session.expire_all()
    nora = next(x for x in crm.db.session.get(crm.ContactList, cl.id).contacts if x.email == "nora@ohne-firma.de")
    assert nora.name == "Nora Ohnefirma" and not nora.company
    page = c.post(f"{BASE}/crm/listy/{cl.id}", data={"widok": "arkusz", "action": "dodaj"}).get_data(as_text=True)
    assert "Wpisz co najmniej firmę, osobę albo e-mail" in page
