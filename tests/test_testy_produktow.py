"""Testy produktów: leady z formularzy błyskawicznych Meta (Lead Ads) — webhook (weryfikacja, podpis, zapis bez
duplikatów), zapas „Pobierz z Meta”, połączenie strony, zakładka i przeniesienie do leadów. Graph API zamockowane
(bez internetu). Ten sam plik w CRM PL i LT/DE."""
import hashlib
import hmac
import json
from datetime import datetime

import pytest
import requests

import crm

SECRET, VERIFY, TOKEN = "test-app-secret", "test-verify-token", "test-page-token"
PAGE_ID, FORM_ID = "999", "111"
FORM = {"id": FORM_ID, "name": "Glambot – zapytanie o termin 2027", "questions": [
    {"key": "full_name", "type": "FULL_NAME"}, {"key": "email", "type": "EMAIL"},
    {"key": "phone_number", "type": "PHONE"},
    {"key": "jaki_to_event?", "label": "Jaki to event?", "type": "CUSTOM"},
    {"key": "ilu_gości_będzie?", "label": "Ilu gości będzie?", "type": "CUSTOM"},
    {"key": "data_i_miasto_wydarzenia", "label": "Data i miasto wydarzenia", "type": "CUSTOM"}]}


def lead_json(lid, name="Anna Testowa", form_id=FORM_ID):
    return {"id": lid, "created_time": "2026-12-09T10:00:00+0000", "form_id": form_id, "ad_name": "Glambot – wideo 1",
            "campaign_name": "Glambot test 12/2026", "platform": "fb", "field_data": [
                {"name": "full_name", "values": [name]}, {"name": "email", "values": [f"{lid.lower()}@glambot-test.pl"]},
                {"name": "phone_number", "values": ["+48600100200"]}, {"name": "jaki_to_event?", "values": ["wesele"]},
                {"name": "ilu_gości_będzie?", "values": ["120"]},
                {"name": "data_i_miasto_wydarzenia", "values": ["12.06.2027, Kraków"]}]}


def leadgen(*lids):
    return {"object": "page", "entry": [{"id": PAGE_ID, "time": 1765274400, "changes": [
        {"field": "leadgen", "value": {"leadgen_id": lid, "form_id": FORM_ID, "page_id": PAGE_ID,
                                       "created_time": 1765274400, "ad_id": "5"}} for lid in lids]}]}


class Resp:
    def __init__(self, data, status=200):
        self.status_code, self._data = status, data

    def json(self):
        return self._data


class FakeGraph:
    """Graph API: /me, formularze strony, leady formularza, pojedynczy lead, formularz, subskrypcje strony."""

    def __init__(self):
        self.calls, self.leads, self.form_leads, self.forms, self.subscribed = [], {}, [], {FORM_ID: FORM}, False

    def __call__(self, method, url, params=None, timeout=None, **_kw):
        params = dict(params or {})
        assert params.get("access_token") == TOKEN and timeout, "token strony i limit czasu przy każdym zapytaniu"
        path = url.split("/v26.0/", 1)[1]
        self.calls.append((method, path, params))
        if path == "me":
            return Resp({"id": PAGE_ID, "name": "Robonova"})
        if path == f"{PAGE_ID}/leadgen_forms":
            return Resp({"data": [{"id": f["id"], "name": f["name"], "status": "ACTIVE"} for f in self.forms.values()]})
        if path == f"{FORM_ID}/leads":
            return Resp({"data": self.form_leads})
        if path == f"{PAGE_ID}/subscribed_apps":
            if method == "POST":
                self.subscribed = params.get("subscribed_fields") == "leadgen"
                return Resp({"success": True})
            return Resp({"data": [{"name": "RoboRent CRM", "id": "1", "subscribed_fields": ["leadgen"]}]
                         if self.subscribed else []})
        if path in self.forms:
            return Resp(self.forms[path])
        if path in self.leads:
            return Resp(self.leads[path])
        return Resp({"error": {"message": "Unsupported get request", "code": 100}}, 400)

    def count(self, path):
        return sum(1 for _m, p, _q in self.calls if p == path)


@pytest.fixture
def app():
    with crm.app.app_context():
        yield crm.app


@pytest.fixture
def graph(app, monkeypatch):
    for k, v in (("META_APP_SECRET", SECRET), ("META_VERIFY_TOKEN", VERIFY), ("META_PAGE_TOKEN", TOKEN)):
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("META_FORM_PRODUCTS", raising=False)
    monkeypatch.delenv("META_GRAPH_VERSION", raising=False)
    monkeypatch.setattr(crm, "META_WEBHOOK_ASYNC", False)  # webhook przetwarza od razu — test widzi wynik
    fake = FakeGraph()
    monkeypatch.setattr(requests, "request", fake)
    crm.ProductTestLead.query.delete()
    crm.AppSetting.query.filter(crm.AppSetting.key.like("meta_leads%")).delete(synchronize_session=False)
    crm.db.session.commit()
    return fake


def post_hook(c, payload, secret=SECRET, sig=None):
    raw = json.dumps(payload).encode()
    if sig is None:
        sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return c.post("/webhook/meta-leads", data=raw, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})


def as_user(uid):
    c = crm.app.test_client()
    c.set_cookie("crm_user", str(uid))
    return c


def errors():
    return crm._setting_json(crm.META_ERRORS_KEY, [])


def test_webhook_verification_get(graph, monkeypatch):
    c = crm.app.test_client()
    ok = c.get(f"/webhook/meta-leads?hub.mode=subscribe&hub.verify_token={VERIFY}&hub.challenge=1158201444")
    assert ok.status_code == 200 and ok.get_data(as_text=True) == "1158201444"
    assert c.get("/webhook/meta-leads?hub.mode=subscribe&hub.verify_token=zly&hub.challenge=1").status_code == 403
    assert c.get(f"/webhook/meta-leads?hub.mode=unsubscribe&hub.verify_token={VERIFY}&hub.challenge=1").status_code == 403
    monkeypatch.delenv("META_VERIFY_TOKEN")
    assert c.get("/webhook/meta-leads?hub.mode=subscribe&hub.verify_token=&hub.challenge=1").status_code == 403


def test_webhook_rejects_bad_signature(graph, monkeypatch):
    c = crm.app.test_client()
    graph.leads["L1"] = lead_json("L1")
    assert post_hook(c, leadgen("L1"), sig="sha256=" + "0" * 64).status_code == 403
    assert post_hook(c, leadgen("L1"), sig="").status_code == 403, "bez podpisu"
    assert post_hook(c, leadgen("L1"), secret="inny-sekret").status_code == 403, "podpis innym sekretem"
    monkeypatch.delenv("META_APP_SECRET")
    assert post_hook(c, leadgen("L1")).status_code == 403, "bez META_APP_SECRET nic nie wchodzi"
    assert crm.ProductTestLead.query.count() == 0 and not graph.calls, "nic nie zapisane, Meta nie pytana"
    assert any("zły podpis" in e["text"] for e in errors()) and any("META_APP_SECRET" in e["text"] for e in errors())
    assert crm.meta_leads_status()["failing"], "błąd widać w zakładce i na „Stan CRM”"


def test_leadgen_webhook_saves_lead_once_and_notifies_team(graph):
    c = crm.app.test_client()
    graph.leads["L100"] = lead_json("L100")
    before = crm.Notice.query.filter_by(kind="produkt").count()
    leads_before = crm.Lead.query.count()
    r = post_hook(c, leadgen("L100"))
    assert r.status_code == 200 and r.get_data(as_text=True) == "ok"
    t = crm.ProductTestLead.query.one()
    assert (t.meta_lead_id, t.product, t.meta_form_id, t.form_name) == ("L100", "Glambot", FORM_ID, FORM["name"])
    assert (t.full_name, t.email, t.phone) == ("Anna Testowa", "l100@glambot-test.pl", "+48600100200")
    assert (t.ad_name, t.campaign_name, t.platform, t.status) == ("Glambot – wideo 1", "Glambot test 12/2026", "fb", "nowy")
    assert t.meta_created_at == datetime(2026, 12, 9, 10, 0) and t.market == crm.meta_market()
    ans = {a["pytanie"]: a["odpowiedz"] for a in json.loads(t.answers)}
    assert ans == {"Imię i nazwisko": "Anna Testowa", "E-mail": "l100@glambot-test.pl", "Telefon": "+48600100200",
                   "Jaki to event?": "wesele", "Ilu gości będzie?": "120",
                   "Data i miasto wydarzenia": "12.06.2027, Kraków"}, "wszystkie pola, pytania po polsku"
    assert crm.Notice.query.filter_by(kind="produkt").count() - before == len(crm.USERS), "dzwonek dla całego zespołu"
    note = crm.Notice.query.filter_by(kind="produkt").order_by(crm.Notice.id.desc()).first()
    assert "Glambot" in note.title and "wesele" in note.body
    assert as_user(note.user_id).get(f"/crm/powiadomienia/{note.id}").headers["Location"].endswith("/crm/testy-produktow")
    assert crm.Lead.query.count() == leads_before, "test nie trafia do lejka"
    assert post_hook(c, leadgen("L100")).status_code == 200
    assert crm.ProductTestLead.query.count() == 1 and graph.count("L100") == 1, "bez duplikatów, bez drugiego pobrania"
    assert crm.meta_leads_status()["webhook_at"] and not crm.meta_leads_status()["failing"]
    odd = {"object": "page", "entry": [{"id": PAGE_ID, "changes": ["x", {"field": "feed", "value": {"leadgen_id": "L9"}},
                                                                 {"field": "leadgen", "value": "x"}]}, "y"]}
    assert post_hook(c, odd).status_code == 200 and crm.ProductTestLead.query.count() == 1, "dziwny payload nie wywraca"
    assert TOKEN not in json.dumps(errors()) + (crm.get_setting(crm.META_FORMS_KEY) or "")


def test_product_from_env_mapping_form_name_or_other(graph, monkeypatch):
    assert crm.meta_product("1", "GLAMBOT — test wiosna") == "Glambot"
    assert crm.meta_product("222", "Robot na wesele – zapytanie") == "Inny"
    monkeypatch.setenv("META_FORM_PRODUCTS", json.dumps({"222": "Robot barman"}))
    assert crm.meta_product("222", "Robot na wesele – zapytanie") == "Robot barman"
    monkeypatch.setenv("META_FORM_PRODUCTS", "to nie JSON")
    assert crm.meta_product("222", "x") == "Inny"
    graph.forms["222"] = {"id": "222", "name": "Robot na wesele – zapytanie"}  # bez pytań: etykiety z kluczy
    graph.leads["L150"] = dict(lead_json("L150", form_id="222"))
    post_hook(crm.app.test_client(), leadgen("L150"))
    t = crm.ProductTestLead.query.filter_by(meta_lead_id="L150").one()
    assert t.product == "Inny" and "Jaki to event?" in [a["pytanie"] for a in json.loads(t.answers)]


def test_fetch_from_meta_backup_and_retry(graph):
    c = crm.app.test_client()
    graph.form_leads = [lead_json("L200"), lead_json("L201", "Jan Testowy")]
    assert c.post("/crm/testy-produktow/pobierz").status_code == 302
    assert crm.ProductTestLead.query.count() == 2 and graph.count("me") == 1 and graph.count(f"{PAGE_ID}/leadgen_forms") == 1
    c.post("/crm/testy-produktow/pobierz")
    assert crm.ProductTestLead.query.count() == 2, "drugie pobranie bez duplikatów"
    # webhook, którego leada Meta jeszcze nie oddała → błąd + ponowienie przy następnym pobraniu
    assert post_hook(c, leadgen("L300")).status_code == 200
    assert crm._setting_json(crm.META_RETRY_KEY, []) == ["L300"] and crm.meta_leads_status()["failing"]
    graph.leads["L300"] = lead_json("L300")
    c.post("/crm/testy-produktow/pobierz")
    assert crm.ProductTestLead.query.filter_by(meta_lead_id="L300").count() == 1
    assert crm._setting_json(crm.META_RETRY_KEY, []) == [] and not crm.meta_leads_status()["failing"]
    assert crm.meta_leads_status()["fetch_at"] and crm.meta_leads_status()["page"]["name"] == "Robonova"


def test_tab_auto_fetch_nav_and_hidden_without_meta(graph, monkeypatch):
    c = crm.app.test_client()
    graph.form_leads = [lead_json("L500")]
    html = c.get("/crm/testy-produktow").get_data(as_text=True)
    assert "Testy produktów" in html and "Pobierz z Meta" in html and "/webhook/meta-leads" in html
    assert "Jaki to event?" in html and "wesele" in html and "L500".lower() + "@glambot-test.pl" in html
    assert 'href="/crm/testy-produktow"' in html, "pozycja w menu"
    assert graph.count("me") == 1, "samo pobranie przy otwarciu zakładki"
    c.get("/crm/testy-produktow")
    assert graph.count("me") == 1, "nie częściej niż co 5 minut"
    assert "Leady z Meta" in c.get("/crm/stan").get_data(as_text=True)
    for k in ("META_APP_SECRET", "META_VERIFY_TOKEN", "META_PAGE_TOKEN"):
        monkeypatch.delenv(k)
    assert c.get("/crm/testy-produktow").status_code == 404, "bez META_* funkcji nie ma (CRM LT/DE)"
    assert c.post("/crm/testy-produktow/pobierz").status_code == 404
    page = c.get("/crm/").get_data(as_text=True)
    assert "/crm/testy-produktow" not in page and "Leady z Meta" not in c.get("/crm/stan").get_data(as_text=True)


def test_status_note_and_convert_to_lead(graph):
    graph.leads["L400"] = lead_json("L400")
    post_hook(crm.app.test_client(), leadgen("L400"))
    t = crm.ProductTestLead.query.filter_by(meta_lead_id="L400").one()
    user = crm.USERS[0]
    c = as_user(user["id"])
    c.post(f"/crm/testy-produktow/{t.id}", data={"status": "w_kontakcie", "notes": "Dzwoniłem, chce wycenę"})
    assert t.status == "w_kontakcie" and t.notes == "Dzwoniłem, chce wycenę"
    r = c.post(f"/crm/testy-produktow/{t.id}/przenies")
    lead = crm.db.session.get(crm.Lead, t.converted_lead_id)
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/crm/leads/{lead.id}")
    assert t.status == "przeniesiony" and lead.source == "Meta – Glambot (test)" and lead.stage == "Nowy"
    assert (lead.company, lead.contact_name, lead.contact_email, lead.contact_phone) == (
        "Anna Testowa", "Anna Testowa", "l400@glambot-test.pl", "+48600100200")
    assert lead.market == crm.meta_market() and lead.assigned_to == user["id"]
    assert "Jaki to event?: wesele" in lead.notes and "Data i miasto wydarzenia: 12.06.2027, Kraków" in lead.notes
    assert "Notatka z testu: Dzwoniłem, chce wycenę" in lead.notes and FORM["name"] in lead.notes
    assert lead.handled_at is not None, "kontakt już był — bez alarmu „nowy lead bez kontaktu”"
    assert crm.StageHistory.query.filter_by(lead_id=lead.id, to_stage="Nowy").count() == 1
    n = crm.Lead.query.count()
    c.post(f"/crm/testy-produktow/{t.id}/przenies")
    c.post(f"/crm/testy-produktow/{t.id}", data={"status": "nowy"})
    assert crm.Lead.query.count() == n and t.status == "przeniesiony", "drugi raz nie tworzy leada, status zostaje"
    assert f"Lead #{lead.id}" in c.get("/crm/testy-produktow").get_data(as_text=True)


def test_standard_fields_city_and_company_are_kept(graph):
    """Pytania standardowe Meta poza kontaktem (miasto, firma…) są widoczne w zakładce i trafiają do przeniesionego leada."""
    data = lead_json("L600")
    data["field_data"] += [{"name": "city", "values": ["Kraków"]}, {"name": "company_name", "values": ["Eventy Sp. z o.o."]}]
    graph.leads["L600"] = data
    c = as_user(crm.USERS[0]["id"])
    post_hook(c, leadgen("L600"))
    t = crm.ProductTestLead.query.filter_by(meta_lead_id="L600").one()
    html = c.get("/crm/testy-produktow").get_data(as_text=True)
    assert "Miasto" in html and "Kraków" in html and "Eventy Sp. z o.o." in html
    c.post(f"/crm/testy-produktow/{t.id}/przenies")
    lead = crm.db.session.get(crm.Lead, t.converted_lead_id)
    assert lead.company == "Eventy Sp. z o.o." and lead.contact_name == "Anna Testowa" and lead.location == "Kraków"
    assert "Miasto: Kraków" in lead.notes and "Firma: Eventy Sp. z o.o." in lead.notes
    assert "E-mail:" not in lead.notes, "kontakt jest w polach leada, nie dubluje się w notatkach"


def test_connect_page_board_only(graph):
    board = [u for u in crm.USERS if crm.team_role(u)["key"] == "zarzad"]
    others = [u for u in crm.USERS if crm.team_role(u)["key"] != "zarzad"]
    assert board, "ktoś z Zarządu"
    if others:
        assert as_user(others[0]["id"]).post("/crm/testy-produktow/polacz").status_code == 403
        assert "Połącz stronę z CRM" not in as_user(others[0]["id"]).get("/crm/testy-produktow").get_data(as_text=True)
        assert not graph.subscribed
    c = as_user(board[0]["id"])
    r = c.post("/crm/testy-produktow/polacz")
    assert r.status_code == 302 and graph.subscribed and "po%C5%82%C4%85czona" in r.headers["Location"]
    post = [q for m, p, q in graph.calls if m == "POST"]
    assert post == [{"subscribed_fields": "leadgen", "access_token": TOKEN}], "tylko pole leadgen, token strony"
    st = crm.meta_leads_status()["subs"]
    assert st["leadgen"] and st["page"] == "Robonova"
    html = c.get("/crm/testy-produktow").get_data(as_text=True)
    assert "Połącz stronę z CRM" in html and "aktywna" in html
    assert c.post("/crm/testy-produktow/sprawdz").status_code == 302
