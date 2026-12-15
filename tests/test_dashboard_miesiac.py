"""Dashboard miesiąca (pierwsza pozycja w menu) i „📵 Zadzwoniłem, nie odebrał” przy oczekujących leadach.
Ten sam plik w CRM PL i LT/DE."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import crm


@pytest.fixture
def app():
    with crm.app.app_context():
        yield crm.app


def mk(company, source, created, stage="Nowy", closed_at=None, **kw):
    lead = crm.Lead(company=company, source=source, stage=stage, created_at=created, assigned_to=crm.USERS[0]["id"],
                    market=crm._default_market(), **kw)
    crm.db.session.add(lead)
    crm.db.session.flush()
    crm.db.session.add(crm.StageHistory(lead_id=lead.id, from_stage=None, to_stage="Nowy", changed_at=created))
    if closed_at:
        crm.db.session.add(crm.StageHistory(lead_id=lead.id, from_stage="Nowy", to_stage=stage, changed_at=closed_at))
    crm.db.session.commit()
    return lead


def month_key(dt):
    local = crm.to_local(dt)
    return (local.year, local.month)


def test_month_dashboard_counts_sources_and_closing(app):
    now = datetime.utcnow()
    cur = month_key(now)
    first = datetime(cur[0], cur[1], 1, 12)  # środek pierwszego dnia miesiąca — bez kłopotu ze strefą czasu
    prev_dt = first - timedelta(days=10)
    prev = month_key(prev_dt)
    before = crm.month_stats()
    mk("Formularz Nowy", "Formularz 33bots.pl", first)
    mk("Mail Wygrany", "Mail kontakt@", first, stage="Wygrany", closed_at=now, value_pln=5000, currency="PLN")
    mk("ClickUp Stracony", "ClickUp", first, stage="Stracony", closed_at=now, lost_reason="cena")
    mk("Polecenie", "Polecenie", first)
    mk("Zeszły miesiąc", "Formularz 33bots.pl", prev_dt, stage="Wygrany", closed_at=now)  # wpadł wcześniej, wygrany teraz
    mk("Poczekalnia", "ClickUp", first, clickup_pending=True)  # nie liczy się (czeka w „Z ClickUp”)
    after = crm.month_stats()

    def d(key, *path):
        a, b = after[key], before.get(key) or crm._dm_empty()
        for p in path:
            a, b = a[p], b[p]
        return a - b

    assert d(cur, "in") == 4 and d(cur, "mail_total") == 2
    assert [d(cur, "in_by", k) for k in ("form", "mail", "ads", "inne")] == [1, 1, 1, 1]
    assert d(cur, "won") == 2 and d(cur, "won_by", "mail") == 1 and d(cur, "won_by", "form") == 1, "wygrane w miesiącu"
    assert d(cur, "lost") == 1 and d(cur, "cohort_won") == 1, "z leadów tego miesiąca wygrany jeden"
    assert d(prev, "in") == 1 and d(prev, "cohort_won") == 1 and d(prev, "won") == 0
    assert after[cur]["current"] and after[cur]["rate"] == round(100 * after[cur]["won"] / after[cur]["in"])
    assert list(after)[-1] == cur, "od najstarszego do bieżącego"

    c = crm.app.test_client()
    html = c.get("/crm/miesiac").get_data(as_text=True)
    assert "Dashboard miesiąca" in html and after[cur]["label"] in html and "Wszystkie miesiące" in html
    assert "✦ Z poczty / strony" in html and "Formularz na stronie (Formspree)" in html and "Mail (kontakt@ i zwykły)" in html
    assert "Reklamy (ClickUp / Meta)" in html and "Skąd te liczby?" in html
    nav = html[html.index("<nav>"):]
    assert nav.index('href="/crm/miesiac"') < nav.index('href="/crm/"'), "Dashboard na samej górze menu, nad Moim dniem"
    prev_html = c.get(f"/crm/miesiac?m={prev[0]}-{prev[1]:02d}").get_data(as_text=True)
    assert f"<h2>{after[prev]['label']}" in prev_html, "archiwalny miesiąc"
    assert c.get("/crm/miesiac?m=1999-01").status_code == 200 and c.get("/crm/miesiac?m=zle").status_code == 200


def _kind(source, clickup=None, lead_id=0, inbox=()):
    return crm._dm_kind(SimpleNamespace(source=source, clickup_task_id=clickup, id=lead_id), set(inbox))


def test_month_dashboard_reads_real_old_sources():
    """Źródła wpisywane w lecie 2026, zanim był automat poczty: „SEO” to lead ze strony, „Meta Ads” to reklama,
    puste źródło to „bez źródła”, a nie „inne”."""
    for src in ("SEO", "Seo", "SEO / strona", "Google", "ze strony"):
        assert _kind(src) == "seo", src
    for src in ("Formularz 33bots.pl", "formularz", "Formularz na stronie", "Formspree"):
        assert _kind(src) == "form", src
    for src in ("Mail kontakt@", "Mail", "mail", "mail (kontakt@33bots.pl) po rozmowie telefonicznej", "e-mail"):
        assert _kind(src) == "mail", src
    for src in ("ClickUp", "ClickUp DE", "Meta", "Meta Ads", "Meta (reklamy)", "Meta – Glambot (test)", "Facebook",
                "Google Ads", "Instagram"):
        assert _kind(src) == "ads", src
    for src in ("Polecenie", "Telefon", "Targi", "Agencja", "Partner DE", "Pracownik AI: Ola"):
        assert _kind(src) == "inne", src
    assert _kind("SEO", clickup="t1") == "seo", "wpisane źródło wygrywa z dopiętym później zadaniem z ClickUp"
    assert _kind("mail", clickup="t1") == "mail"
    assert _kind("", clickup="t1") == "ads" and _kind(None, clickup="t1") == "ads"
    assert _kind("", lead_id=7, inbox=[7]) == "mail", "puste źródło, ale lead założony z maila na kontakt@"
    assert _kind("") == "brak" and _kind(None) == "brak" and _kind("  ") == "brak"
    assert set(crm.DM_MAIL_KINDS) == {"form", "mail", "seo"}


def test_month_dashboard_counts_seo_as_mail_and_lists_missing_sources(app):
    now = datetime.utcnow()
    cur = month_key(now)
    first = datetime(cur[0], cur[1], 1, 12)
    before = crm.month_stats()
    mk("Stare SEO", "SEO", first)
    mk("Stare SEO z ClickUp", "SEO", first, clickup_task_id="cu-seo-1")
    mk("Meta Ads Ręcznie", "Meta Ads", first)
    nosrc = mk("Bez Źródła Sp. z o.o.", "", first)
    inbox_lead = mk("Z Kontakt Bez Źródła", None, first)
    crm.db.session.add(crm.InboxMessage(message_key=f"dm-test-{inbox_lead.id}", status="lead", lead_id=inbox_lead.id))
    crm.db.session.commit()
    after = crm.month_stats()
    b = before.get(cur) or crm._dm_empty()
    a = after[cur]
    assert a["in"] - b["in"] == 5
    assert a["in_by"]["seo"] - b["in_by"]["seo"] == 2 and a["in_by"]["mail"] - b["in_by"]["mail"] == 1
    assert a["mail_total"] - b.get("mail_total", 0) == 3, "SEO i mail z kontakt@ to ✦ poczta / strona"
    assert a["in_by"]["ads"] - b["in_by"]["ads"] == 1 and a["in_by"]["brak"] - b["in_by"]["brak"] == 1
    assert a["in_by"]["inne"] == b["in_by"]["inne"], "puste źródło nie wpada do „inne”"
    rows = {(k, t): n for k, t, n in a["source_rows"]}
    assert rows[("seo", "SEO")] >= 2 and rows[("brak", "(puste)")] >= 1 and rows[("mail", "(puste) + mail z kontakt@")] >= 1
    assert sum(r["first"] for r in after.values()) == 1, "jeden miesiąc oznaczony jako start CRM"
    html = crm.app.test_client().get("/crm/miesiac").get_data(as_text=True)
    assert "Bez Źródła Sp. z o.o." in html and f'href="/crm/leads/{nosrc.id}"' in html, "lista do uzupełnienia źródła"
    assert "Bez źródła" in html and "✦ Poczta / strona" in html and "Strona / SEO (wpisane ręcznie)" in html


def test_no_answer_counts_missed_calls_from_task_comments(app):
    """Nieodebrany telefon zapisany wcześniej przyciskiem 📵 przy zadaniu (komentarz) też jest próbą."""
    lead = mk("Komentarz Zadania", "ClickUp", datetime.utcnow() - timedelta(minutes=30), contact_phone="600700801")
    task = crm.Activity(lead_id=lead.id, kind="call", due_date=datetime.utcnow(), assigned_to=crm.USERS[0]["id"])
    crm.db.session.add(task)
    crm.db.session.flush()
    crm.db.session.add(crm.ActivityComment(activity_id=task.id, author_id=crm.USERS[0]["id"], text="📵 Nie odebrał (1. próba)"))
    crm.db.session.commit()
    assert crm.no_answer_info(lead.id)["n"] == 1
    c = crm.app.test_client()
    r = c.post(f"/crm/leads/{lead.id}/nie-odebral", headers={"X-Requested-With": "fetch"})
    assert "×2" in r.json["label"], "druga próba, nie pierwsza"
    assert "(2. próba)" in crm.Activity.query.filter_by(lead_id=lead.id, outcome="nie_odebral").one().notes


def test_no_answer_keeps_lead_waiting_and_red(app):
    lead = mk("Nie Odbiera", "Formularz 33bots.pl", datetime.utcnow() - timedelta(minutes=20), contact_phone="600700800")
    uid = crm.USERS[0]["id"]
    assert lead.id in [l.id for l in crm.unhandled_leads(crm._default_market())]
    c = crm.app.test_client()
    c.set_cookie("crm_user", str(uid))
    r = c.post(f"/crm/leads/{lead.id}/nie-odebral", headers={"X-Requested-With": "fetch"})
    assert r.status_code == 200 and r.json["ok"] and "Nie odebrał" in r.json["label"]
    r = c.post(f"/crm/leads/{lead.id}/nie-odebral", headers={"X-Requested-With": "fetch"})
    assert "×2" in r.json["label"]
    crm.db.session.expire_all()
    lead = crm.db.session.get(crm.Lead, lead.id)
    assert lead.handled_at is None and lead.id in [l.id for l in crm.unhandled_leads(crm._default_market())], \
        "nieodebrany telefon to nie kontakt — lead zostaje w oczekujących"
    tries = crm.Activity.query.filter_by(lead_id=lead.id, outcome="nie_odebral").all()
    assert len(tries) == 2 and all(a.done for a in tries)
    assert crm.Activity.query.filter(crm.Activity.lead_id == lead.id, crm.Activity.done.isnot(True)).count() == 0, \
        "bez zadania i bez maila"
    card = c.get(f"/crm/leads/{lead.id}").get_data(as_text=True)
    assert "na-badge" in card and "Nie odebrał ×2" in card and "Zadzwoniłem, nie odebrał" in card
    home = c.get("/crm/").get_data(as_text=True)
    assert "Nie odebrał ×2" in home and "na-row" in home and "fcNoAnswer" in home, "„Pilne” w Moim dniu na czerwono"
    assert "naCall(" in home, "przycisk w oknie nowych leadów"
    # przekierowanie bez fetch (formularz na karcie leada)
    assert c.post(f"/crm/leads/{lead.id}/nie-odebral").status_code == 302
    # rozmowa w końcu odbyta → lead obsłużony, znika z oczekujących
    c.post(f"/crm/leads/{lead.id}/obsluzony", data={"how": "telefon", "client_type": "firma"})
    assert lead.id not in [l.id for l in crm.unhandled_leads(crm._default_market())]
