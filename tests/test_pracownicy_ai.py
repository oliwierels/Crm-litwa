"""Pracownicy AI (parts/pracownicy_ai.py i parts/pracownicy_ai_zlecenia.py — te same pliki w CRM PL i LT/DE):
twarde limity pilnowane przez kod (pauza, brak zlecenia, godziny, dzienny limit, odstęp, maile bez odpowiedzi,
„nie kontaktować”, klienci zespołu), weryfikator przed każdą wysyłką, zlecenia opracowywane z Claude'em (pytania →
plan → zatwierdzenie), artefakty w piaskownicy, osobny konektor MCP tylko z narzędziami pracownika i zakładka w CRM.
Bez prawdziwego Claude'a i bez wysyłki."""
import base64
import json
from datetime import datetime, timedelta

import pytest

import crm

SECRET = "sekret-pracownika-testowy"
BEARER = {"Authorization": f"Bearer {SECRET}"}
WORK_TIME = datetime(2027, 1, 12, 10, 30)  # wtorek, 10:30
PNG_1PX = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000""1f15c4890000000d49444154789c6360f8cf00000301010018dd8db00000000049454e44ae426082")).decode()


@pytest.fixture(scope="module")
def app():
    with crm.app.app_context():
        yield crm.app


@pytest.fixture
def checker(monkeypatch):
    """Weryfikator bez prawdziwego Claude'a: werdykt z verdict["next"], zapamiętuje, co dostał do sprawdzenia."""
    state = {"next": {"ok": True, "problemy": [], "uwagi": []}, "seen": []}

    def fake_tool(model, system, text, tool, max_tokens=4096):
        assert tool["name"] == "werdykt"
        state["seen"].append(text)
        return state["next"]

    monkeypatch.setattr(crm, "_ai_client", lambda: object())
    monkeypatch.setattr(crm, "_ai_forced_tool", fake_tool)
    return state


@pytest.fixture
def sent(monkeypatch, checker):
    """Zamiast SMTP: lista wysłanych maili; czas pracy: wtorek 10:30; weryfikator przepuszcza."""
    out = []

    def fake_send(to, subject, body, sender_name, **kw):
        out.append({"to": to, "subject": subject, "body": body, "headers": kw.get("headers") or {},
                    "attachments": kw.get("attachments") or [], "sender": kw.get("sender") or {}})
        crm._smtp_send.last_msgid = f"<m{len(out)}@test>"
        return None

    monkeypatch.setattr(crm, "_smtp_send", fake_send)
    crm._smtp_send.last_msgid = crm._smtp_send.last_warning = None
    monkeypatch.setattr(crm, "_warsaw_now", lambda: WORK_TIME)
    return out


def worker(status="pracuje", approved=True, **kw):
    """Pracownik z zatwierdzonym zleceniem i celem liczonym z firm (2 zainteresowane)."""
    w = crm.AiWorker(name=kw.pop("name", "Test"), status=status, sender_id=1, market=crm._default_market(), **kw)
    crm.db.session.add(w)
    crm.db.session.flush()
    b = crm.AiWorkerBrief(worker_id=w.id, idea="Agencje", title="Agencje", status="zatwierdzone" if approved else "szkic",
                          plan=json.dumps({"zadania": [{"tytul": "Pisz", "opis": "x", "umiejetnosci": "y",
                                                        "zasady": ["Rabat najwyżej 10%"]}]}))
    crm.db.session.add(b)
    crm.db.session.flush()
    g = crm.AiWorkerGoal(worker_id=w.id, brief_id=b.id, title="2 zainteresowane agencje", target_count=2,
                         success_stage="zainteresowana")
    crm.db.session.add(g)
    crm.db.session.commit()
    return w, g


def target(w, email, company="Agencja", **kw):
    added, skipped = crm.aiw_add_targets(w, [{"company": company, "email": email, **kw}])
    crm.db.session.commit()
    assert added, skipped
    return added[0]


def call(wid, name, args=None, headers=None):
    if headers is None:  # domyślnie własny klucz tego pracownika
        headers = {"Authorization": f"Bearer {crm.aiw_token(crm.db.session.get(crm.AiWorker, wid))}"}
    return crm.app.test_client().post(f"/mcp-pracownik/{wid}", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args or {}}})


def result(r):
    return json.loads(r.json["result"]["content"][0]["text"])


def test_paused_or_without_brief_sends_nothing(app, sent):
    w, _g = worker(status="wstrzymany")
    t = target(w, "a1@agencja-test.pl")
    res = crm.aiw_send_mail(w, t, "Dzień dobry", "Treść")
    assert "wstrzymany" in res["error"] and not sent
    assert crm.AiWorkerLog.query.filter_by(worker_id=w.id, kind="blokada").count() == 1
    assert crm.aiw_brief(w)["STOP"]
    w2, _ = worker(approved=False)
    t2 = target(w2, "a2@agencja-test.pl")
    assert "zatwierdzonego zlecenia" in crm.aiw_send_mail(w2, t2, "Dzień dobry", "Treść")["error"] and not sent
    assert "zatwierdzonego" in crm.aiw_brief(w2)["STOP"]


def test_hours_weekend_and_gap(app, sent, monkeypatch):
    w, _g = worker(min_gap_min=10)
    t1, t2 = target(w, "b1@agencja-test.pl"), target(w, "b2@agencja-test.pl")
    monkeypatch.setattr(crm, "_warsaw_now", lambda: datetime(2027, 1, 16, 11, 0))  # sobota
    assert "weekend" in crm.aiw_send_mail(w, t1, "T", "B")["error"]
    monkeypatch.setattr(crm, "_warsaw_now", lambda: datetime(2027, 1, 12, 20, 0))  # wtorek wieczorem
    assert "Poza godzinami" in crm.aiw_send_mail(w, t1, "T", "B")["error"]
    monkeypatch.setattr(crm, "_warsaw_now", lambda: WORK_TIME)
    ok = crm.aiw_send_mail(w, t1, "Współpraca", "Dzień dobry — krótko o robotach.")
    assert ok["ok"] and sent[0]["to"] == "b1@agencja-test.pl"
    assert sent[0]["headers"].get("List-Unsubscribe"), "zimny mail ma link do wypisania"
    assert t1.stage == "napisano" and t1.touches == 1 and "—" not in sent[0]["body"]
    assert "Za szybko" in crm.aiw_send_mail(w, t2, "T", "B")["error"] and len(sent) == 1


def test_daily_limit_touches_and_pause_between(app, sent):
    w, _g = worker(max_per_day=2, min_gap_min=1, max_touches=2, days_between=3)
    a, b, c = (target(w, f"c{i}@agencja-test.pl") for i in range(3))
    assert crm.aiw_send_mail(w, a, "T", "B")["ok"]
    w.last_sent_at -= timedelta(minutes=5)
    assert "najwcześniej" in crm.aiw_send_mail(w, a, "T2", "B2")["error"], "ta sama firma: przerwa dni"
    assert crm.aiw_send_mail(w, b, "T", "B")["ok"]
    w.last_sent_at -= timedelta(minutes=5)
    assert "Dzienny limit" in crm.aiw_send_mail(w, c, "T", "B")["error"]
    # następne dni: follow-up do a, a potem limit maili bez odpowiedzi
    for row in crm.AiWorkerLog.query.filter_by(worker_id=w.id, kind="mail_out").all():
        row.created_at -= timedelta(days=4)
    a.last_out_at -= timedelta(days=4)
    w.last_sent_at -= timedelta(days=4)
    assert crm.aiw_send_mail(w, a, "Follow-up", "B")["ok"] and a.touches == 2
    assert sent[-1]["headers"].get("In-Reply-To") == "<m1@test>", "follow-up w wątku naszego maila"
    a.last_out_at -= timedelta(days=4)
    w.last_sent_at -= timedelta(minutes=5)
    assert "bez odpowiedzi" in crm.aiw_send_mail(w, a, "Trzeci", "B")["error"]


def test_crm_clients_and_do_not_contact(app, sent):
    lead = crm.Lead(company="Klient zespołu", stage="Oferta", assigned_to=3, contact_email="klient@zespol-test.pl")
    crm.db.session.add(lead)
    crm.db.session.commit()
    w, _g = worker()
    t = target(w, "KLIENT@zespol-test.pl")
    assert "już w CRM" in crm.aiw_send_mail(w, t, "T", "B")["error"]
    w2, _ = worker(name="Drugi")
    t2 = target(w2, "nie@agencja-test.pl")
    t2.stage = "nie_kontaktowac"
    crm.db.session.commit()
    t3 = target(w, "nie@agencja-test.pl")
    assert t3.stage == "nie_kontaktowac", "adres z listy „nie kontaktować” od razu oznaczony"
    assert crm.aiw_send_mail(w, t3, "T", "B")["error"] and not sent


def test_checker_sends_back_for_correction(app, sent, checker, monkeypatch):
    w, _g = worker(min_gap_min=1)
    t = target(w, "f1@agencja-test.pl", company="Agencja Fakt")
    crm.aiw_tool(w, "wycena", {"km": 100})  # wycena trafia do dziennika — weryfikator ją widzi
    checker["next"] = {"ok": False, "problemy": ["Cena 9 999 zł nie pochodzi z kalkulatora"],
                       "jak_poprawic": "Użyj ceny z wyceny."}
    res = crm.aiw_send_mail(w, t, "Oferta", "Cena 9 999 zł.\nZ pozdrowieniami")
    assert "poprawki" in res["error"] and res["problemy"] and not sent
    assert t.stage == "nowa" and not t.touches, "odrzucony mail niczego nie zmienia"
    fix = crm.AiWorkerLog.query.filter_by(worker_id=w.id, kind="korekta").one()
    assert "9 999" in fix.text and "kalkulatora" in fix.text
    seen = checker["seen"][-1]
    assert "Agencja Fakt" in seen and "Rabat najwyżej 10%" in seen and "WYCENY" in seen and "Cena 9 999 zł" in seen
    checker["next"] = {"ok": True, "problemy": [], "uwagi": ["krótszy temat"]}
    res = crm.aiw_send_mail(w, t, "Oferta", "Cena z kalkulatora.\nZ pozdrowieniami")
    assert res["ok"] and res["uwagi_weryfikatora"] == ["krótszy temat"] and len(sent) == 1
    assert "Weryfikator: OK" in crm.AiWorkerLog.query.filter_by(worker_id=w.id, kind="mail_out").one().text
    monkeypatch.setattr(crm, "_ai_client", lambda: None)  # weryfikator nie działa → nic nie wychodzi
    t2 = target(w, "f2@agencja-test.pl")
    w.last_sent_at -= timedelta(minutes=5)
    res = crm.aiw_send_mail(w, t2, "Dzień dobry", "Treść")
    assert "niedostępny" in res["error"] and len(sent) == 1


def test_replies_optout_and_warm_reply(app, sent):
    w, g = worker(max_per_day=1, min_gap_min=1)
    a, b = target(w, "d1@agencja-test.pl"), target(w, "d2@agencja-test.pl")
    assert crm.aiw_send_mail(w, a, "Roboty na eventy", "B")["ok"]
    w.last_sent_at -= timedelta(minutes=5)
    assert crm.aiw_send_mail(w, b, "Roboty na eventy", "B")["error"]  # limit dzienny 1
    now = datetime.utcnow()
    m1 = crm.MailMessage(mailbox="test", folder="in", from_addr="d1@agencja-test.pl", subject="Re: Roboty na eventy",
                         message_id="<odp1@klient>", date=now, body_text="Chętnie, prosimy o cennik dla agencji.")
    m2 = crm.MailMessage(mailbox="test", folder="in", from_addr="d2@agencja-test.pl", subject="Re: x",
                         message_id="<odp2@klient>", date=now, body_text="Proszę nie piszcie do nas więcej.")
    crm.db.session.add_all([m1, m2])
    crm.db.session.commit()
    new = crm.aiw_new_replies(w)
    assert {r["firma_id"] for r in new} == {a.id, b.id}
    assert a.stage == "odpowiedz" and b.stage == "nie_kontaktowac"
    assert not crm.aiw_new_replies(w), "przeczytane nie wracają"
    assert len(crm.aiw_new_replies(w, days=2)) == 2, "dni=N pokazuje znowu, bez zmian"
    res = crm.aiw_send_mail(w, a, "Re: Roboty na eventy", "Cennik w załączeniu", reply_to_id=m1.id)
    assert res["ok"], "odpowiedź w rozmowie nie zjada limitu dziennego"
    assert sent[-1]["headers"]["In-Reply-To"] == "<odp1@klient>" and "List-Unsubscribe" not in sent[-1]["headers"]
    # zainteresowana → lead w CRM, postęp celu, cel osiągnięty po 2
    out = crm.aiw_tool(w, "zmien_firme", {"firma_id": a.id, "etap": "zainteresowana", "notatka": "chce umowę ramową"})
    lead = crm.db.session.get(crm.Lead, a.lead_id)
    assert out["ok"] and lead and lead.source.startswith("Pracownik AI") and lead.contact_email == a.email
    assert crm.aiw_goal_info(g)["zrobione"] == 1 and g.status == "aktywny"
    c = target(w, "d3@agencja-test.pl")
    crm.aiw_tool(w, "zmien_firme", {"firma_id": c.id, "etap": "umowa"})
    assert crm.db.session.get(crm.AiWorkerGoal, g.id).status == "osiagniety"


if "lt" in crm.markets.MARKETS:  # CRM LT/DE: oferta (mail i PDF) tylko w języku rynku
    OFFER = {"client": "Agentūra Pasiūlymas", "price": "5 500 €", "price_title": "Paketas 8 h", "intro": "Robotas G1 renginyje.",
             "cover": [{"label": "Vieta", "value": "Vilnius"}],
             "cards": [{"label": "Programa", "title": "Pasveikinimas", "items": ["Pokalbiai su svečiais"]},
                       {"label": "Kaina", "title": "Aptarnavimas", "items": ["Operatorius", "Atvykimas"]}]}
    OFFER_MAIL = ("Pasiūlymas agentūrai", "Laba diena, siunčiame pasiūlymą robotui jūsų renginyje. Su pagarba")
else:
    OFFER = {"client": "Agencja Oferta", "price": "5 500 zł", "price_title": "Pakiet 8 h", "intro": "Robot G1 na evencie.",
             "cover": [{"label": "Dla", "value": "Agencja Oferta"}],
             "cards": [{"label": "Program", "title": "Powitanie", "items": ["Rozmowy z gośćmi"]},
                       {"label": "W cenie", "title": "Obsługa", "items": ["Operator"]}]}
    OFFER_MAIL = ("Oferta dla agencji", "W załączeniu oferta.")


def test_offer_goes_out_with_pdf_and_lead(app, sent, checker):
    if "wyslij_oferte" not in {t["name"] for t in crm.aiw_tools()}:
        pytest.skip("ten CRM nie ma ofert PDF")
    w, g = worker(min_gap_min=1)
    t = target(w, "oferta@agencja-test.pl", company="Agencja Oferta")
    res = crm.aiw_tool(w, "wyslij_oferte", {"firma_id": t.id, "temat": OFFER_MAIL[0], "tresc": OFFER_MAIL[1],
                                             "wartosc": 5500, "oferta": OFFER})
    assert res.get("ok"), res
    assert "TREŚĆ PDF OFERTY" in checker["seen"][-1], "weryfikator widzi treść PDF"
    assert sent[-1]["to"] == "oferta@agencja-test.pl" and sent[-1]["attachments"][0][0].endswith(".pdf")
    lead = crm.db.session.get(crm.Lead, t.lead_id)
    assert t.stage == "oferta" and lead.stage == "Oferta" and lead.value_pln == 5500
    assert crm.aiw_goal_info(g)["zrobione"] == 1
    w.last_sent_at -= timedelta(minutes=5)
    t.stage = "odmowa"
    crm.db.session.commit()
    assert "Odmowa" in crm.aiw_tool(w, "wyslij_oferte", {"firma_id": t.id, "temat": "x", "tresc": "y", "oferta": OFFER})["error"]


def test_artifacts_any_format_and_sandboxed(app, sent):
    w, _g = worker()
    md = crm.aiw_tool(w, "zapisz_artefakt", {"tytul": "Raport tygodnia", "rodzaj": "raport", "format": "markdown",
                                             "tresc": "# Tydzień 1\n- 12 maili\n<script>alert(1)</script>"})
    aid = md["artefakt"]["id"]
    again = crm.aiw_tool(w, "zapisz_artefakt", {"artefakt_id": aid, "tresc": "# Tydzień 1\n- 14 maili"})
    assert again["artefakt"]["wersja"] == 2 and crm.aiw_tool(w, "pobierz_artefakt", {"artefakt_id": aid})["tresc"].endswith("14 maili")
    html = crm.aiw_tool(w, "zapisz_artefakt", {"tytul": "Wykres", "format": "html",
                                               "tresc": "<h1>Wykres</h1><script>document.title='x'</script>"})
    png = crm.aiw_tool(w, "zapisz_artefakt", {"tytul": "Grafika", "rodzaj": "grafika", "plik_base64": PNG_1PX,
                                              "mime": "image/png", "nazwa_pliku": "grafika.png"})
    assert png["ok"] and png["artefakt"]["format"] == "file"
    assert "base64" in crm.aiw_tool(w, "zapisz_artefakt", {"tytul": "Zły", "plik_base64": "!!!", "mime": "image/png"})["error"]
    c = crm.app.test_client()
    page = c.get(f"/crm/pracownicy/{w.id}/artefakt/{aid}").get_data(as_text=True)
    assert "14 maili" in page
    hpage = c.get(f"/crm/pracownicy/{w.id}/artefakt/{html['artefakt']['id']}").get_data(as_text=True)
    assert 'sandbox="allow-scripts allow-popups"' in hpage and "allow-same-origin" not in hpage
    assert "&lt;h1&gt;Wykres" in hpage, "HTML artefaktu tylko w srcdoc piaskownicy, nie w stronie CRM"
    raw = c.get(f"/crm/pracownicy/{w.id}/artefakt/{png['artefakt']['id']}/plik")
    assert raw.status_code == 200 and raw.mimetype == "image/png" and raw.data.startswith(b"\x89PNG")
    hraw = c.get(f"/crm/pracownicy/{w.id}/artefakt/{html['artefakt']['id']}/plik")
    assert hraw.headers["Content-Security-Policy"].startswith("sandbox") and "connect-src 'none'" in hraw.headers["Content-Security-Policy"]
    other, _ = worker(name="Obcy")
    assert c.get(f"/crm/pracownicy/{other.id}/artefakt/{aid}").status_code == 404
    assert crm.aiw_tool(other, "pobierz_artefakt", {"artefakt_id": aid})["error"]
    assert "Raport tygodnia" in c.get(f"/crm/pracownicy/{w.id}").get_data(as_text=True)
    w.status = "wstrzymany"
    crm.db.session.commit()
    assert "wstrzymany" in crm.aiw_tool(w, "zapisz_artefakt", {"tytul": "X", "tresc": "y"})["error"]


def test_manual_goal_progress(app, sent):
    w, g = worker()
    manual = crm.AiWorkerGoal(worker_id=w.id, brief_id=g.brief_id, title="5 artykułów", target_count=5)
    crm.db.session.add(manual)
    crm.db.session.commit()
    assert "liczy CRM" in crm.aiw_tool(w, "zapisz_postep", {"cel_id": g.id, "zrobione": 9})["error"]
    out = crm.aiw_tool(w, "zapisz_postep", {"cel_id": manual.id, "zrobione": 5, "komentarz": "5 tekstów w artefaktach"})
    assert out["ok"] and out["cel"]["zrobione"] == 5 and manual.status == "osiagniety"


def test_brief_questions_plan_revise_approve(app, monkeypatch):
    """Zlecenie: szkic → Claude pyta → odpowiedzi → plan → poprawka → zatwierdzenie (cele na kartę pracownika)."""
    calls = []
    plan = {"cel_glowny": "Umowy ramowe z agencjami", "cele": [
        {"tytul": "10 agencji zainteresowanych", "ile": 10, "jak_mierzyc": "etap firmy", "etap_firmy": "zainteresowana",
         "termin": "2027-01-29"},
        {"tytul": "Raport obiekcji", "ile": 1, "jak_mierzyc": "artefakt", "etap_firmy": ""}],
        "zadania": [{"tytul": "Znajdź agencje", "opis": "50 agencji z Polski", "umiejetnosci": "Szukaj w Google Maps",
                     "zasady": ["Tylko prawdziwe adresy"], "rezultat": "lista w CRM"}],
        "zasady": ["Rabat najwyżej 10%"], "ryzyka": [{"ryzyko": "Spam", "jak_ograniczamy": "15 maili dziennie"}],
        "pomysly": ["Mail z GIF-em robota"], "artefakty": ["Tabela obiekcji"],
        "zakres": "Ok. 3000 agencji eventowych w Polsce — szukamy do wyczerpania źródeł.",
        "zrodla": ["Katalogi branżowe", "Mapy"],
        "segment_kreatywny": {"udzial": "20% czasu", "eksperymenty": [
            {"hipoteza": "Temat z nazwą ich eventu zwiększa odpowiedzi", "jak_sprawdzic": "A/B na 40 mailach",
             "miara": "% odpowiedzi"}]},
        "waskie_gardla": [{"waskie_gardlo": "Reputacja skrzynki zespołu", "rozwiazanie": "Osobna skrzynka z rozgrzewką"}],
        "przygotowanie": [
            {"co": "Osobna skrzynka do outreachu", "dlaczego": "Reputacja skrzynek zespołu", "rodzaj": "skrzynka",
             "kto": "czlowiek", "blokuje": True},
            {"co": "Dostęp do płatnej bazy agencji", "dlaczego": "Szybsze szukanie", "rodzaj": "dane",
             "kto": "czlowiek", "blokuje": False}]}

    def fake_tool(model, system, text, tool, max_tokens=4096):
        calls.append(text)
        assert tool["name"] == "opracuj_zlecenie" and "Nie ma jednego procesu" in system
        if len(calls) == 1:
            return {"tytul": "Agencje — umowy ramowe", "jak_rozumiem": "Chodzi o stałą współpracę z agencjami.",
                    "pytania": ["Jaki rabat dla agencji?", "Jaki region?"]}
        if len(calls) == 2:
            return {"tytul": "Agencje — umowy ramowe", "jak_rozumiem": "Jasne.", "pytania": [], "plan": plan}
        return {"tytul": "Agencje — umowy ramowe", "jak_rozumiem": "Jasne.", "pytania": [],
                "plan": dict(plan, zasady=["Rabat najwyżej 5%"])}

    monkeypatch.setattr(crm, "_ai_client", lambda: object())
    monkeypatch.setattr(crm, "_ai_forced_tool", fake_tool)
    monkeypatch.setattr(crm, "_start_job", lambda kind, fn, *a: (fn(*a), "job-test")[1])
    monkeypatch.setattr(crm, "deliverability_report", lambda: [  # bez internetu: domena nadawcy bez DMARC
        {"domain": crm.USERS[0]["email"].split("@")[-1], "spf": ["v=spf1 ~all"], "dkim": ["default"], "dmarc": [],
         "mx": [], "tips": ["Brak DMARC: dodaj rekord TXT."], "ok": False}])
    monkeypatch.setattr(crm, "_warsaw_now", lambda: WORK_TIME)
    w, _g = worker(approved=False, status="pracuje", name="Briefowy")
    c = crm.app.test_client()
    r = c.post(f"/crm/pracownicy/{w.id}/zlecenie", data={"idea": "Napisz do 50 agencji, 10 zainteresowanych umową ramową."})
    b = crm.AiWorkerBrief.query.filter_by(worker_id=w.id).order_by(crm.AiWorkerBrief.id.desc()).first()
    assert r.status_code == 302 and b.status == "szkic"
    assert "Opracuj z Claude" in c.get(f"/crm/pracownicy/{w.id}/zlecenie/{b.id}").get_data(as_text=True)
    url = f"/crm/pracownicy/{w.id}/zlecenie/{b.id}/opracuj"
    assert c.post(url, data={"mode": "start"}).status_code == 200
    assert b.status == "pytania" and b.title == "Agencje — umowy ramowe"
    page = c.get(f"/crm/pracownicy/{w.id}/zlecenie/{b.id}").get_data(as_text=True)
    assert "Jaki rabat dla agencji?" in page and "Chodzi o stałą współpracę" in page
    c.post(url, data={"mode": "answers", "odp_0": "Najwyżej 10%", "odp_1": "Cała Polska"})
    assert "Najwyżej 10%" in calls[1] and "Cała Polska" in calls[1], "Claude dostaje odpowiedzi"
    assert "STAN CRM" in calls[1] and "DMARC BRAK" in calls[1], "Claude widzi stan skrzynki i dostarczalności"
    assert b.status == "gotowe"
    page = c.get(f"/crm/pracownicy/{w.id}/zlecenie/{b.id}").get_data(as_text=True)
    assert "Szukaj w Google Maps" in page and "Zatwierdź i przekaż" in page and "Mail z GIF-em robota" in page
    for text in ("Ok. 3000 agencji", "Segment kreatywny", "Temat z nazwą ich eventu", "Reputacja skrzynki zespołu",
                 "Osobna skrzynka do outreachu"):
        assert text in page, text
    assert c.post(url, data={"mode": "revise", "feedback": ""}).status_code == 400
    c.post(url, data={"mode": "revise", "feedback": "rabat 5%"})
    assert "rabat 5%" in calls[2] and "Rabat najwyżej 5%" in b.plan and b.status == "gotowe"
    assert c.post(f"/crm/pracownicy/{w.id}/zlecenie/{b.id}/zatwierdz").status_code == 302
    # przygotowanie: potrzeby z planu + braki z kontroli CRM (skrzynka nadawcy bez hasła SMTP)
    assert b.status == "przygot"
    needs = crm.AiWorkerNeed.query.filter_by(brief_id=b.id).all()
    by = {n.title: n for n in needs}
    assert by["Osobna skrzynka do outreachu"].blocking and not by["Dostęp do płatnej bazy agencji"].blocking
    assert any(n.source == "crm" and "SMTP" in n.title for n in needs)
    brief = crm.aiw_brief(w)
    assert not brief["mozna_wysylac_teraz"] and "przygotowanie" in brief["dlaczego_nie"]
    assert [z for z in brief["zlecenia"] if z["id"] == b.id], "pracownik już widzi zlecenie i może szukać"
    assert len(brief["potrzeby"]["otwarte"]) == len(needs)
    t = target(w, "przyg@agencja-test.pl")
    assert "przygotowanie" in crm.aiw_send_mail(w, t, "Dzień dobry", "Treść")["error"]
    assert "Przygotowanie" in c.get(f"/crm/pracownicy/{w.id}/zlecenie/{b.id}").get_data(as_text=True)
    for n in needs:
        if n.blocking:
            c.post(f"/crm/pracownicy/{w.id}/potrzeba/{n.id}", data={"action": "zrobione", "answer": "gotowe", "back": b.id})
    assert b.status == "zatwierdzone", "po odhaczeniu blokujących potrzeb zlecenie rusza samo"
    assert crm.aiw_brief(w)["potrzeby"]["zalatwione_ostatnio"][0]["odpowiedz"] == "gotowe"
    goals = {g.title: g for g in crm.AiWorkerGoal.query.filter_by(brief_id=b.id)}
    assert goals["10 agencji zainteresowanych"].success_stage == "zainteresowana"
    assert goals["10 agencji zainteresowanych"].deadline.isoformat() == "2027-01-29"
    assert goals["Raport obiekcji"].success_stage is None, "cel bez etapu — postęp zgłasza pracownik"
    brief = crm.aiw_brief(w)
    mine = [z for z in brief["zlecenia"] if z["id"] == b.id][0]
    assert mine["plan"]["zadania"][0]["umiejetnosci"] == "Szukaj w Google Maps" and len(mine["cele"]) == 2
    assert mine["ustalenia"][0]["odpowiedzi"] == ["Najwyżej 10%", "Cała Polska"]
    assert c.post(url, data={"mode": "start"}).status_code == 400, "zatwierdzonego nie opracowuje się od nowa"
    c.post(f"/crm/pracownicy/{w.id}/zlecenie/{b.id}/zakoncz")
    assert b.status == "zakonczone" and all(g.status == "zakonczony" for g in goals.values())
    assert not crm.AiWorkerNeed.query.filter_by(brief_id=b.id, status="otwarte").count(), "zakończone — potrzeby zamknięte"


def test_warmup_bounces_needs_and_own_mailbox(app, sent, monkeypatch):
    w, _g = worker(max_per_day=15, min_gap_min=1)
    assert crm.aiw_daily_cap(w) == 8, "rozgrzewka: pierwszego dnia 8"
    crm.db.session.add(crm.AiWorkerLog(worker_id=w.id, kind="mail_out", cold=True, text="x",
                                       created_at=datetime.utcnow() - timedelta(days=1)))
    crm.db.session.commit()
    assert crm.aiw_daily_cap(w) == 12, "po dniu wysyłki +4"
    crm.app.test_client().post(f"/crm/pracownicy/{w.id}/ustawienia", data={
        "rozgrzewka": "1", "skrzynka": "nowa@outreach-test.pl", "max_per_day": "15", "min_gap_min": "1"})
    assert crm.aiw_daily_cap(w) == 8, "nowa skrzynka: rozgrzewka od początku (dni starej skrzynki się nie liczą)"
    crm.app.test_client().post(f"/crm/pracownicy/{w.id}/ustawienia", data={
        "rozgrzewka": "1", "skrzynka": "nowa@outreach-test.pl", "max_per_day": "15", "min_gap_min": "1", "name": "Test 2"})
    assert crm.aiw_daily_cap(w) == 8 and crm.aiw_cfg(w)["rozgrzewka_od"], "zapis bez zmiany skrzynki nic nie psuje"
    crm.aiw_set_cfg(w, skrzynka="", rozgrzewka_od="")
    crm.aiw_set_cfg(w, rozgrzewka=False)
    assert crm.aiw_daily_cap(w) == 15
    # odbicia: zwrotka serwera z adresem firmy → „zły adres”; 5 odbić i ≥ 8% → pracownik sam się wstrzymuje
    ts = [target(w, f"zly{i}@agencja-test.pl") for i in range(5)]
    for t in ts:
        w.last_sent_at = datetime.utcnow() - timedelta(minutes=5)
        assert crm.aiw_send_mail(w, t, "Dzień dobry", "Treść")["ok"]
    for t in ts:
        crm.db.session.add(crm.MailMessage(mailbox="test", folder="in", from_addr="mailer-daemon@poczta.example",
                                           subject="Undelivered Mail Returned to Sender", date=datetime.utcnow(),
                                           body_text=f"Delivery to {t.email} failed: user unknown"))
    crm.db.session.commit()
    assert crm.aiw_scan_bounces(w) == 5
    assert all(t.stage == "zly_adres" for t in ts) and w.status == "wstrzymany"
    assert crm.AiWorkerNeed.query.filter_by(worker_id=w.id, source="crm", status="otwarte").count() == 1
    assert crm.aiw_scan_bounces(w) == 0, "ta sama zwrotka nie liczy się dwa razy"
    # prośba pracownika (wąskie gardło) → widać w CRM i w menu; odpowiedź wraca do pracownika
    w.status = "pracuje"
    crm.db.session.commit()
    out = crm.aiw_tool(w, "zglos_potrzebe", {"co": "Dostęp do katalogu agencji", "dlaczego": "Google daje 200 wyników",
                                             "rodzaj": "dane", "blokuje": False})
    assert out["ok"] and crm.aiw_nav_badge()["count"] >= 2
    again = crm.aiw_tool(w, "zglos_potrzebe", {"co": "Dostęp do katalogu agencji", "dlaczego": "x"})
    assert again["potrzeba"]["id"] == out["potrzeba"]["id"], "bez duplikatów"
    page = crm.app.test_client().get(f"/crm/pracownicy/{w.id}").get_data(as_text=True)
    assert "Dostęp do katalogu agencji" in page and "prośba pracownika" in page
    crm.app.test_client().post(f"/crm/pracownicy/{w.id}/potrzeba/{out['potrzeba']['id']}",
                               data={"action": "zrobione", "answer": "Login w notatce zlecenia"})
    done = crm.aiw_brief(w)["potrzeby"]["zalatwione_ostatnio"]
    assert any(n["odpowiedz"] == "Login w notatce zlecenia" for n in done)
    # własna skrzynka pracownika: bez hasła nic nie wychodzi (żadnego cichego wysyłania ze wspólnej skrzynki)
    crm.aiw_set_cfg(w, skrzynka="outreach@outreach-test.pl", nadawca="Zespół 33Bots")
    t = target(w, "wlasna@agencja-test.pl")
    w.last_sent_at = datetime.utcnow() - timedelta(minutes=5)
    assert "SMTP_PASS_PRACOWNIK" in crm.aiw_send_mail(w, t, "Dzień dobry", "Treść")["error"]
    monkeypatch.setenv(f"SMTP_PASS_PRACOWNIK{w.id}", "haslo")
    assert crm.aiw_send_mail(w, t, "Dzień dobry", "Treść")["ok"]
    assert sent[-1]["sender"]["email"] == "outreach@outreach-test.pl" and sent[-1]["sender"]["full_name"] == "Zespół 33Bots"


def test_shared_blocker_holds_every_brief(app, monkeypatch):
    """Ta sama blokująca potrzeba w dwóch zleceniach: żadne nie rusza, dopóki jej nie załatwią; jedno kliknięcie zamyka obie."""
    monkeypatch.setattr(crm, "aiw_crm_needs", lambda w: [])
    w, _g = worker(approved=False)
    need = {"co": "Osobna skrzynka do outreachu", "dlaczego": "reputacja", "rodzaj": "skrzynka", "kto": "czlowiek",
            "blokuje": True}
    b1 = crm.AiWorkerBrief.query.filter_by(worker_id=w.id).one()
    b2 = crm.AiWorkerBrief(worker_id=w.id, idea="Hotele", title="Hotele", status="gotowe")
    crm.db.session.add(b2)
    for b in (b1, b2):
        b.status, b.plan = "gotowe", json.dumps({"cele": [], "przygotowanie": [need]})
    crm.db.session.commit()
    crm.aiw_approve_brief(b1, crm.USERS[0])
    crm.aiw_approve_brief(b2, crm.USERS[0])
    crm.db.session.commit()
    assert b1.status == "przygot" and b2.status == "przygot", "drugie zlecenie nie rusza obok niezałatwionej blokady"
    rows = crm.AiWorkerNeed.query.filter_by(worker_id=w.id, status="otwarte").all()
    assert sorted(n.brief_id for n in rows) == sorted([b1.id, b2.id])
    with crm.app.test_request_context():
        assert len([a for a in crm.aiw_action_items([w]) if a.get("need")]) == 1, "w „Czeka na Was” raz"
    assert len(crm.aiw_brief(w)["potrzeby"]["otwarte"]) == 1
    crm.app.test_client().post(f"/crm/pracownicy/{w.id}/potrzeba/{rows[0].id}", data={"action": "zrobione", "answer": "Jest"})
    assert crm.AiWorkerNeed.query.filter_by(worker_id=w.id, status="otwarte").count() == 0
    assert b1.status == "zatwierdzone" and b2.status == "zatwierdzone"


def test_mcp_endpoint_only_worker_tools(app, sent, monkeypatch):
    monkeypatch.setenv("MCP_SECRET", SECRET)
    monkeypatch.delenv("CRM_PASSWORD", raising=False)
    w, _g = worker()
    other, _ = worker(name="Inny")
    mine = {"Authorization": f"Bearer {crm.aiw_token(w)}"}
    assert crm.aiw_token(w).startswith("aiw_") and crm.aiw_token(w) != crm.aiw_token(other)
    assert call(w.id, "moje_zadanie", headers={}).status_code == 401
    assert call(w.id, "moje_zadanie", headers={"Authorization": "Bearer zly"}).status_code == 401
    assert call(w.id, "moje_zadanie", headers=BEARER).status_code == 401, "MCP_SECRET nie otwiera pracownika"
    assert call(other.id, "moje_zadanie", headers=mine).status_code == 401, "klucz jednego pracownika nie otwiera innego"
    assert call(999999, "moje_zadanie", headers=mine).status_code == 401
    regular = crm.app.test_client().post("/mcp/oliwier", headers=mine, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert regular.status_code == 401, "klucz pracownika nie otwiera zwykłego konektora (send_email bez limitów)"
    tools = crm.app.test_client().post(f"/mcp-pracownik/{w.id}", headers=mine,
                                       json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"moje_zadanie", "wyslij_mail", "nowe_odpowiedzi", "dodaj_firmy", "zapisz_wpis", "zapisz_artefakt",
            "moje_artefakty", "pobierz_artefakt", "zapisz_postep"} <= names
    assert not names & {"send_email", "update_lead", "create_lead", "find_leads"}, "pracownik nie ma zwykłych narzędzi"
    brief = result(call(w.id, "moje_zadanie"))
    assert brief["mozna_wysylac_teraz"] and brief["zlecenia"][0]["cele"][0]["ile"] == 2 and brief["zasady_stale"]
    added = result(call(w.id, "dodaj_firmy", {"firmy": [{"firma": "Agencja MCP", "email": "e1@agencja-test.pl"},
                                                         {"firma": "Zły", "email": "to-nie-mail"}]}))
    assert len(added["dodane"]) == 1 and added["pominiete"][0]["powod"] == "niepoprawny e-mail"
    tid = added["dodane"][0]["id"]
    r = call(w.id, "wyslij_mail", {"firma_id": tid, "temat": "Dzień dobry", "tresc": "Krótko o robotach."})
    assert not r.json["result"]["isError"] and sent[-1]["to"] == "e1@agencja-test.pl"
    t_other = target(other, "obcy@agencja-test.pl")
    assert result(call(w.id, "wyslij_mail", {"firma_id": t_other.id, "temat": "x", "tresc": "y"}))["error"]
    assert result(call(w.id, "zapisz_wpis", {"typ": "raport", "tekst": "Dzień 1: 1 mail."}))["ok"]
    w.status = "wstrzymany"
    crm.db.session.commit()
    assert "wstrzymany" in result(call(w.id, "dodaj_firmy", {"firmy": [{"firma": "X"}]}))["error"]
    assert result(call(w.id, "moje_zadanie"))["STOP"]
    old = crm.aiw_token(w)
    crm.app.test_client().post(f"/crm/pracownicy/{w.id}/klucz")
    assert crm.aiw_token(w) != old and call(w.id, "moje_zadanie", headers={"Authorization": f"Bearer {old}"}).status_code == 401


class FakeSMTP:
    raw = []

    def __init__(self, host, port, timeout=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, user, pwd):
        pass

    def sendmail(self, sender, to, raw):
        FakeSMTP.raw.append(raw)


def test_cold_mail_unsubscribe_header_has_real_address(app, checker, monkeypatch):
    """Prawdziwy _smtp_send (bez sieci): {login} w List-Unsubscribe zamienia się na adres skrzynki nadawcy."""
    import email
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USER", "biuro@example.com")
    monkeypatch.setenv("SMTP_PASS", "haslo")
    for u in crm.USERS:
        monkeypatch.delenv(f"SMTP_PASS_{u['name'].upper()}", raising=False)
    monkeypatch.setattr(crm.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(crm, "_imap_save_sent", lambda *a, **k: None)
    monkeypatch.setattr(crm, "_warsaw_now", lambda: WORK_TIME)
    FakeSMTP.raw.clear()
    w, _g = worker(name="Nagłówki")
    t = target(w, "naglowek@agencja-test.pl")
    assert crm.aiw_send_mail(w, t, "Dzień dobry", "Krótko o robotach.\nZ pozdrowieniami")["ok"]
    msg = email.message_from_bytes(FakeSMTP.raw[-1])
    assert msg["List-Unsubscribe"] == "<mailto:biuro@example.com?subject=NIE>"


def test_pages_and_assistant_tool(app, monkeypatch):
    monkeypatch.setattr(crm, "_smtp_send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("bez wysyłki")))
    c = crm.app.test_client()
    r = c.get("/crm/pracownicy")
    body = r.get_data(as_text=True)
    assert r.status_code == 200 and "Pracownicy AI" in body and "Weryfikator" in body
    if "pl" in crm.markets.MARKETS:
        seeded = crm.AiWorker.query.filter_by(name="Pracownik 1").first()
        assert seeded and seeded.status == "wstrzymany", "Pracownik 1 czeka wstrzymany na pilotaż"
        idea = crm.AiWorkerBrief.query.filter_by(worker_id=seeded.id).one()
        assert idea.status == "szkic" and "50 agencji" in idea.idea, "szkic zlecenia czeka na opracowanie"
    r = c.post("/crm/pracownicy/nowy")
    w = crm.AiWorker.query.order_by(crm.AiWorker.id.desc()).first()
    assert r.status_code == 302 and w.status == "wstrzymany"
    c.post(f"/crm/pracownicy/{w.id}/firmy", data={"paste": "Agencja A; a@agencja-strona.pl; Anna; 600100200\n"
                                                         "Agencja B, b@agencja-strona.pl\nAgencja A2; a@agencja-strona.pl"})
    assert crm.AiWorkerTarget.query.filter_by(worker_id=w.id).count() == 2
    t = crm.AiWorkerTarget.query.filter_by(worker_id=w.id, company="Agencja A").first()
    assert t.contact_name == "Anna" and t.phone == "600100200" and t.goal_id is None
    c.post(f"/crm/pracownicy/{w.id}/ustawienia", data={"name": "Ania", "max_per_day": "7", "hour_from": "8",
                                                        "hour_to": "16", "weekdays_only": "1", "rules": "Krótko."})
    assert w.name == "Ania" and w.max_per_day == 7 and w.hour_to == 16
    c.post(f"/crm/pracownicy/{w.id}/status", data={"status": "pracuje"})
    assert w.status == "pracuje" and crm.aiw_working_count() >= 1
    page = c.get(f"/crm/pracownicy/{w.id}").get_data(as_text=True)
    assert "Brak zatwierdzonego zlecenia" in page and "Czeka na Ciebie" in page and "Cele" in page
    assert "Agencja A" not in page and "/mcp-pracownik/" not in page, "przegląd bez tabel i konfiguracji"
    tabs = {k: c.get(f"/crm/pracownicy/{w.id}?tab={k}") for k, _ in crm.AIW_TABS}
    assert all(r.status_code == 200 for r in tabs.values())
    assert "Agencja A" in tabs["firmy"].get_data(as_text=True)
    assert "&#39;napisano&#39;" not in tabs["firmy"].get_data(as_text=True), "etapy pracownika nie psują formularza leada"
    assert "/mcp-pracownik/" in tabs["ustawienia"].get_data(as_text=True) and "Zasady stałe" in tabs["ustawienia"].get_data(as_text=True)
    assert "Nowe zlecenie" in tabs["zlecenia"].get_data(as_text=True) and "Dyktuj" in tabs["zlecenia"].get_data(as_text=True)
    assert "Ustawienia zmienione" in tabs["dziennik"].get_data(as_text=True)
    assert c.get(f"/crm/pracownicy/{w.id}?tab=firmy&etap=napisano").status_code == 200
    assert c.get(f"/crm/pracownicy/{w.id}?tab=dziennik&grupa=problemy").status_code == 200
    nav = c.get("/crm/blitzkrieg").get_data(as_text=True)
    assert 'href="/crm/pracownicy"' in nav and "Pracownicy AI" in nav, "pozycja w menu"
    c.post("/crm/pracownicy/stop")
    assert w.status == "wstrzymany"
    out, _ = crm._assistant_execute("ai_workers", {}, crm.USERS[0])
    data = json.loads(out)
    assert any(p["nazwa"] == "Ania" for p in data["pracownicy"]) and "weryfikator_7_dni" in data
    one = json.loads(crm._assistant_execute("ai_workers", {"worker_id": w.id}, crm.USERS[0])[0])
    assert one["status"] == "wstrzymany" and "raporty" in one and "artefakty_lista" in one


def test_values_fit_columns():
    """Statusy, rodzaje i etapy mieszczą się w kolumnach (Postgres ucina z błędem; tabele już są na produkcji LT)."""
    cols = {"brief": crm.AiWorkerBrief.status.type.length, "log": crm.AiWorkerLog.kind.type.length,
            "need_kind": crm.AiWorkerNeed.kind.type.length, "need_who": crm.AiWorkerNeed.who.type.length,
            "stage": crm.AiWorkerTarget.stage.type.length, "need_status": crm.AiWorkerNeed.status.type.length}
    assert all(len(k) <= cols["brief"] for k in crm.AIW_BRIEF_STATUSES)
    assert all(len(k) <= cols["log"] for k in crm.AIW_LOG_ICONS)
    assert all(len(k) <= cols["need_kind"] for k in crm.AIW_NEED_KINDS)
    assert all(len(k) <= cols["need_who"] for k in crm.AIW_NEED_WHO)
    assert all(len(k) <= cols["stage"] for k, _ in crm.AIW_STAGES)
    assert all(len(k) <= cols["need_status"] for k in ("otwarte", "zrobione", "pominiete"))
