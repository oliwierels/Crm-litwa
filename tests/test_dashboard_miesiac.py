"""Dashboard miesiąca (pierwsza pozycja w menu) i „📵 Zadzwoniłem, nie odebrał” przy oczekujących leadach.
Ten sam plik w CRM PL i LT/DE."""
from datetime import datetime, timedelta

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
    assert [d(cur, "in_by", k) for k in ("form", "mail", "clickup", "inne")] == [1, 1, 1, 1]
    assert d(cur, "won") == 2 and d(cur, "won_by", "mail") == 1 and d(cur, "won_by", "form") == 1, "wygrane w miesiącu"
    assert d(cur, "lost") == 1 and d(cur, "cohort_won") == 1, "z leadów tego miesiąca wygrany jeden"
    assert d(prev, "in") == 1 and d(prev, "cohort_won") == 1 and d(prev, "won") == 0
    assert after[cur]["current"] and after[cur]["rate"] == round(100 * after[cur]["won"] / after[cur]["in"])
    assert list(after)[-1] == cur, "od najstarszego do bieżącego"

    c = crm.app.test_client()
    html = c.get("/crm/miesiac").get_data(as_text=True)
    assert "Dashboard miesiąca" in html and after[cur]["label"] in html and "Wszystkie miesiące" in html
    assert "✦ Z poczty" in html and "Formularz (Formspree)" in html and "Zwykły mail" in html and "ClickUp (reklamy)" in html
    nav = html[html.index("<nav>"):]
    assert nav.index('href="/crm/miesiac"') < nav.index('href="/crm/"'), "Dashboard na samej górze menu, nad Moim dniem"
    prev_html = c.get(f"/crm/miesiac?m={prev[0]}-{prev[1]:02d}").get_data(as_text=True)
    assert f"<h2>{after[prev]['label']}" in prev_html, "archiwalny miesiąc"
    assert c.get("/crm/miesiac?m=1999-01").status_code == 200 and c.get("/crm/miesiac?m=zle").status_code == 200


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
