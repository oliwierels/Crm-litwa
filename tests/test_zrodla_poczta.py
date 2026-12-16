"""Skąd jest lead bez źródła — szukanie w poczcie (narzędzie MCP lead_source_audit). Ten sam plik w CRM PL i LT/DE."""
import json
from datetime import datetime, timedelta

import pytest

import crm


@pytest.fixture
def app():
    with crm.app.app_context():
        yield crm.app


def mk(company, created, source="", **kw):
    lead = crm.Lead(company=company, source=source, stage="Nowy", created_at=created, assigned_to=crm.USERS[0]["id"],
                    market=crm._default_market(), **kw)
    crm.db.session.add(lead)
    crm.db.session.commit()
    return lead


def hit(lead, when, folder="in", frm="Klient <jan@firma.pl>", subject="Zapytanie", sila="mocny", co="adres: jan@firma.pl",
        box="kontakt@33bots.pl", to="kontakt@33bots.pl"):
    return {"lead": lead.id, "mailbox": box, "folder": folder, "uid": str(abs(hash((lead.id, when, folder))) % 10000),
            "date": when, "from": frm, "to": to, "subject": subject, "sila": sila, "co": co}


def test_terms_strong_and_weak(app):
    lead = mk("SIGNAL IDUNA Polska S.A.", datetime.utcnow(), contact_email="Agnieszka.Gorak@signal-iduna.pl",
              contact_phone="+48 532 541 755", contact_name="Agnieszka Górak")
    terms = crm._ls_terms(lead)
    strong = [t for s, _, t in terms if s == "mocny"]
    weak = [t for s, _, t in terms if s == "slaby"]
    assert "agnieszka.gorak@signal-iduna.pl" in strong and "@signal-iduna.pl" in strong
    assert {"532541755", "532 541 755", "532-541-755"} <= set(strong)
    assert weak == ["SIGNAL IDUNA Polska", "Agnieszka Górak"]
    gmail = mk("Anna Rowicka", datetime.utcnow(), contact_email="anna@gmail.com")
    assert not any(t == "@gmail.com" for _, _, t in crm._ls_terms(gmail)), "darmowa poczta to nie domena firmy"
    for generic in ("urodziny", "Lead 188", "lead pod warszawa mateussz", "dziad", "meble x yeah gym", "DSV", ""):
        assert crm._ls_company_term(generic) is None, generic
    assert crm._ls_company_term("SIM BYDGOSZCZ") == "SIM BYDGOSZCZ"
    assert crm._ls_company_term("Radex — konferencja jedzeniowa (Toruń)") == "Radex"
    assert crm._ls_company_term("Delkom 2000 Sp. z o.o.") == "Delkom 2000"


def test_audit_verdicts(app, monkeypatch):
    t0 = datetime.utcnow() - timedelta(days=30)
    a = mk("Klient Pisał", t0, contact_email="jan@firma.pl")
    b = mk("Formularz Klient", t0, contact_email="ola@gmail.com")
    c = mk("My Pierwsi", t0, contact_phone="600100200")
    d = mk("Odpowiedź Re", t0, contact_email="x@zzz.pl")
    e = mk("Mail Później", t0, contact_email="late@late.pl")
    f = mk("Cisza W Poczcie", t0, contact_email="none@none.pl")
    g = mk("urodziny", t0)  # nic do szukania
    h = mk("Kwiaciarnia Słoneczna", t0)
    i = mk("Przekazany Wewnętrznie", t0, contact_email="fw@fw.pl")
    ready = mk("Ma Źródło", t0, source="Polecenie", contact_email="ma@zrodlo.pl")
    j = mk("Odpisał Na Ofertę", t0, contact_email="re@re.pl")
    fake = {
        a.id: [hit(a, t0 - timedelta(days=1)), hit(a, t0, folder="sent", frm="Bartek <b@33bots.pl>")],
        b.id: [hit(b, t0 + timedelta(hours=1), frm="Formspree <noreply@formspree.io>", co="adres: ola@gmail.com")],
        c.id: [hit(c, t0 + timedelta(hours=2), folder="sent", frm="Oliwier <o.latek@33bots.pl>", subject="Oferta robota",
                   co="telefon: 600100200"), hit(c, t0 + timedelta(days=2), subject="Re: Oferta robota")],
        d.id: [hit(d, t0, folder="sent", frm="Bartek <b@33bots.pl>", subject="Re: wynajem robota")],
        e.id: [hit(e, t0 + timedelta(days=10))],
        j.id: [hit(j, t0 - timedelta(days=3), subject="Re: Oferta wynajmu robota")],
        h.id: [hit(h, t0, sila="slaby", co="firma: Kwiaciarnia Słoneczna")],
        i.id: [hit(i, t0 - timedelta(days=2), frm="Kontakt <kontakt@33bots.pl>"),
               hit(i, t0 - timedelta(days=1), frm="Team DE <info@33bots.de>"), hit(i, t0 + timedelta(days=1))],
    }
    monkeypatch.setattr(crm, "_ls_box_hits", lambda box, jobs: [x for j in jobs for x in fake.get(j["id"], [])])
    data = crm.run_lead_source_audit(boxes=[{"login": "kontakt@33bots.pl"}])
    res = data["wyniki"]
    assert str(ready.id) not in res, "lead z wpisanym źródłem nie jest sprawdzany"
    v = {k: res[str(l.id)]["werdykt"] for k, l in dict(a=a, b=b, c=c, d=d, e=e, f=f, g=g, h=h, i=i, j=j).items()}
    assert v == {"a": "mail", "b": "formularz", "c": "my_pierwsi", "d": "odpowiedz", "e": "pozniej", "f": "brak",
                 "g": "brak_danych", "h": "mail", "i": "mail", "j": "odp_klienta"}
    assert res[str(h.id)]["pewnosc"] == "niska" and res[str(a.id)]["pewnosc"] == "wysoka"
    assert res[str(i.id)]["dowod"]["od"] == "Klient <jan@firma.pl>", "przekazanie z naszej domeny się nie liczy"
    assert res[str(a.id)]["dowod"]["skrzynka"] == "kontakt@33bots.pl"

    # zapis: tylko wskazane, tylko puste źródło, tylko mail / formularz / odpowiedź — z notatką-dowodem
    crm._ls_save(data)
    out = crm.apply_lead_source_audit([a.id, b.id, c.id, d.id, j.id, ready.id, 999999])
    assert {s["id"] for s in out["zapisane"]} == {a.id, b.id, d.id}
    assert {s["id"] for s in out["pominiete"]} == {c.id, j.id, ready.id, 999999}, "odpowiedź klienta na naszą ofertę to nie źródło"
    crm.db.session.expire_all()
    assert crm.db.session.get(crm.Lead, a.id).source == "Mail kontakt@33bots.pl"
    assert crm.db.session.get(crm.Lead, b.id).source.startswith("Formularz")
    assert crm.db.session.get(crm.Lead, d.id).source == "Mail (ustalone z poczty)"
    assert crm.db.session.get(crm.Lead, c.id).source == "" and crm.db.session.get(crm.Lead, ready.id).source == "Polecenie"
    note = crm.Activity.query.filter_by(lead_id=a.id, kind="note").one()
    assert note.notes.startswith("🔎 Źródło ustalone z poczty") and "Zapytanie" in note.notes
    assert crm._dm_kind(crm.db.session.get(crm.Lead, a.id)) == "mail" and crm._dm_kind(crm.db.session.get(crm.Lead, b.id)) == "form"
    assert a.id not in {x for (x,) in crm._contact_done_ids().all()}, "notatka o źródle to nie kontakt z klientem"
    assert crm.apply_lead_source_audit([a.id])["zapisane"] == [], "drugi raz nic nie nadpisuje"


def test_audit_tool_actions(app, monkeypatch):
    started = []
    monkeypatch.setattr(crm, "start_lead_source_audit", lambda ids, month: started.append((ids, month)) or True)
    monkeypatch.setattr(crm, "_ls_mailboxes", lambda: [{"login": "kontakt@33bots.pl"}])
    out = json.loads(crm._assistant_execute("lead_source_audit", {"action": "start", "month": "2026-08"}, crm.USERS[0])[0])
    assert "ruszył skan" in out["info"] and started == [([], "2026-08")]
    assert "error" in crm.lead_source_audit_tool({"action": "start", "month": "sierpień"}, crm.USERS[0])
    assert "error" in crm.lead_source_audit_tool({"action": "zapisz"}, crm.USERS[0])
    lead = mk("Wynik Narzędzia", datetime.utcnow() - timedelta(days=3), contact_email="w@wynik.pl")
    monkeypatch.setattr(crm, "_ls_box_hits", lambda box, jobs: [hit(lead, lead.created_at - timedelta(hours=3))]
                        if any(j["id"] == lead.id for j in jobs) else [])
    crm._ls_save(crm.run_lead_source_audit(lead_ids=[lead.id], boxes=[{"login": "kontakt@33bots.pl"}]))
    res = crm.lead_source_audit_tool({"action": "wyniki", "verdict": "mail"}, crm.USERS[0])
    assert res["stan"] == "gotowe" and res["razem"] == 1 and res["wyniki"][0]["id"] == lead.id
    assert res["podsumowanie"]["mail"] == 1 and "my_pierwsi" in res["werdykty"]
    via = json.loads(crm._assistant_execute(
        "search_mail", {"query": 'audyt-zrodel {"action": "wyniki", "verdict": "mail"}'}, crm.USERS[0])[0])
    assert via["razem"] == 1, "furtka przez search_mail dla konektorów bez nowego narzędzia"
    assert "error" in json.loads(crm._assistant_execute("search_mail", {"query": "audyt-zrodel nie-json"}, crm.USERS[0])[0])
    plain = json.loads(crm._assistant_execute("search_mail", {"query": "zapytanie robot"}, crm.USERS[0])[0])
    assert "razem" not in plain, "zwykłe szukanie działa jak dawniej"
    saved = crm.lead_source_audit_tool({"action": "zapisz", "lead_ids": [lead.id]}, crm.USERS[0])
    assert saved["zapisane"][0]["zrodlo"] == "Mail kontakt@33bots.pl"
    assert any(t["name"] == "lead_source_audit" for t in crm._mcp_tools_payload())


def test_dashboard_shows_mail_check_for_leads_without_source(app):
    now = datetime.utcnow()
    first = datetime(crm.to_local(now).year, crm.to_local(now).month, 1, 12)
    lead = mk("Sprawdzony Bez Maila", first)
    crm._ls_save({"stan": "gotowe", "skonczone": "2026-12-16 01:15",
                  "wyniki": {str(lead.id): {"werdykt": "my_pierwsi", "id": lead.id}, "x": {"werdykt": "?"}}})
    html = crm.app.test_client().get("/crm/miesiac").get_data(as_text=True)
    assert "Sprawdzony Bez Maila" in html and "poczta: pierwszy pisaliśmy my" in html
    assert "sprawdzone w poczcie:" in html and "2026-12-16 01:15" in html
    crm._ls_save({"stan": "blad"})
    assert crm.app.test_client().get("/crm/miesiac").status_code == 200, "bez wyników skanu strona działa jak dawniej"


class FakeIMAP:
    """Skrzynka IMAP na niby: w Odebranych zapytanie klienta, w Wysłanych nasza odpowiedź. Pilnuje trybu tylko do odczytu."""
    MAILS = {
        "INBOX": {b"5": ("Jan <jan@firma-testowa.pl>", "kontakt@33bots.pl", "Tue, 04 Aug 2026 09:15:00 +0200",
                         "Zapytanie o robota", "jan@firma-testowa.pl 600 700 800")},
        "INBOX.Sent": {b"9": ("Bartek <b@33bots.pl>", "jan@firma-testowa.pl", "Tue, 04 Aug 2026 15:00:00 +0200",
                              "Re: Zapytanie o robota", "jan@firma-testowa.pl")},
    }

    def __init__(self, host, port, timeout=None):
        self.box, self.literal = None, None

    def login(self, user, pwd):
        return "OK", [b"ok"]

    def list(self):
        return "OK", [b'(\\HasNoChildren) "." "INBOX"', b'(\\HasNoChildren \\Sent) "." "INBOX.Sent"']

    def select(self, name, readonly=False):
        assert readonly, "tylko do odczytu"
        self.box = name.strip('"')
        return "OK", [b"1"]

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            assert "SINCE" in args and "BEFORE" in args
            term = (self.literal.decode() if args[-1] == "TEXT" else args[-1].strip('"')).lower()
            self.literal = None
            found = [u for u, m in self.MAILS.get(self.box, {}).items() if term in " ".join(m).lower()]
            return "OK", [b" ".join(found)]
        if cmd == "FETCH":
            assert "PEEK" in args[1], "bez oznaczania maili jako przeczytane"
            frm, to, date, subj, _ = self.MAILS[self.box][args[0]]
            raw = f"From: {frm}\r\nTo: {to}\r\nDate: {date}\r\nSubject: {subj}\r\n\r\n".encode()
            return "OK", [(b"1 (UID 5 BODY[HEADER] {%d}" % len(raw), raw), b")"]
        raise AssertionError(cmd)

    def logout(self):
        return "BYE", []


def test_imap_scan_reads_mailbox(app, monkeypatch):
    monkeypatch.setattr(crm._ls_imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.delenv("IMAP_SENT_FOLDER", raising=False)
    lead = mk("Firma Testowa", datetime(2026, 8, 5, 8), contact_email="jan@firma-testowa.pl", contact_phone="600700800")
    data = crm.run_lead_source_audit(lead_ids=[lead.id], boxes=[{"login": "kontakt@33bots.pl", "pwd": "x", "host": "h",
                                                                 "port": 993}])
    r = data["wyniki"][str(lead.id)]
    assert r["werdykt"] == "mail" and r["pewnosc"] == "wysoka" and data["bledy"] == []
    assert r["dowod"]["temat"] == "Zapytanie o robota" and r["dowod"]["folder"] == "in"
    assert r["maili"] == 2, "Odebrane i Wysłane, każdy mail raz"
