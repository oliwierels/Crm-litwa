# Część crm.py — wspólna dla CRM PL i CRM LT/DE (ten sam plik w obu repozytoriach; zmiana tutaj = zmiana w obu).
# Wczytywana przez _include("testy_produktow") na końcu crm.py — działa w przestrzeni nazw crm.py.
# Temat: TESTY PRODUKTÓW — leady z formularzy błyskawicznych Meta (Lead Ads) w osobnej tabeli
#
# - Testujemy popyt na nowe produkty (pierwszy: Glambot, marka Robonova) reklamami z formularzem Meta. Zgłoszenia
#   trafiają do tabeli product_test_leads, a NIE do leads — testy nie psują lejka, statystyk ani alarmów.
#   Zwykłym leadem zgłoszenie staje się dopiero po kliknięciu „Przenieś do leadów”.
# - Funkcja działa tylko tam, gdzie są ustawione zmienne META_* (Railway: CRM PL). Bez nich zakładki nie ma w menu,
#   strony zwracają 404, a webhook odrzuca wszystko (CRM LT/DE).
# - Droga główna: webhook Meta (GET /webhook/meta-leads = weryfikacja, POST = nowy lead; podpis X-Hub-Signature-256
#   z META_APP_SECRET). Webhook podaje tylko id leada — dane pobieramy z Graph API tokenem strony (META_PAGE_TOKEN).
# - Zapas na zgubione webhooki: „Pobierz z Meta” i samo pobranie przy otwarciu zakładki (nie częściej niż co 5 min):
#   /me (strona z tokenu) → /{strona}/leadgen_forms → /{formularz}/leads. Bez duplikatów (meta_lead_id unikalne).
# - Błędy (zły podpis, odmowa Graph API, wygasły token) zapisują się w ustawieniach i są widoczne w zakładce
#   i na stronie „Stan CRM”. Żaden token nie trafia do bazy, logów ani komunikatów.

META_GRAPH_URL = "https://graph.facebook.com"
META_LEAD_FIELDS = "created_time,field_data,form_id,ad_name,campaign_name,platform"
META_KNOWN_PRODUCTS = ("Glambot",)  # nazwa produktu w nazwie formularza → ten produkt
META_OTHER_PRODUCT = "Inny"
META_FETCH_EVERY_S = 300  # samo pobranie przy otwarciu zakładki: nie częściej niż co 5 minut
META_MAX_PAGES = 10  # stron po 100 leadów na formularz przy jednym pobraniu
META_TIMEOUT_S = 10
META_WEBHOOK_ASYNC = True  # webhook odpowiada od razu, a lead pobiera w tle (testy wyłączają, żeby czekać na wynik)
META_ERRORS_KEY = "meta_leads_errors"
META_OK_KEY = "meta_leads_ok"  # ostatnie udane pobranie / webhook — błąd sprzed niego to już historia
META_WEBHOOK_AT_KEY = "meta_leads_webhook_at"
META_FETCH_AT_KEY = "meta_leads_fetch_at"
META_FETCH_CLAIM_KEY = "meta_leads_fetch_claim"
META_FORMS_KEY = "meta_leads_forms"  # form_id → {nazwa formularza, etykiety pytań}
META_PAGE_KEY = "meta_leads_page"  # strona z tokenu: {id, name}
META_SUBS_KEY = "meta_leads_subscription"  # ostatni odczyt subskrypcji strony (subscribed_apps)
META_RETRY_KEY = "meta_leads_retry"  # id leadów z webhooka, których nie udało się pobrać — ponowimy przy pobraniu
META_STATUSES = {"nowy": "Nowy", "w_kontakcie": "W kontakcie", "oferta": "Oferta", "odrzucony": "Odrzucony",
                 "przeniesiony": "Przeniesiony do leadów"}
# pytania standardowe Meta (klucze field_data) po polsku; pytania własne mają etykiety z formularza
META_FIELD_LABELS = {
    "full_name": "Imię i nazwisko", "first_name": "Imię", "last_name": "Nazwisko", "email": "E-mail",
    "work_email": "E-mail służbowy", "phone_number": "Telefon", "work_phone_number": "Telefon służbowy",
    "city": "Miasto", "state": "Województwo", "province": "Województwo", "country": "Kraj", "zip_code": "Kod pocztowy",
    "post_code": "Kod pocztowy", "street_address": "Adres", "company_name": "Firma", "job_title": "Stanowisko",
    "date_of_birth": "Data urodzenia", "gender": "Płeć",
}
# pola kontaktu pokazane osobno (imię, e-mail, telefon) — reszta odpowiedzi, także standardowych (miasto, firma…),
# jest widoczna w zakładce, w powiadomieniu i w notatkach przeniesionego leada
META_CONTACT_KEYS = ("full_name", "first_name", "last_name", "email", "work_email", "phone_number",
                     "work_phone_number", "phone")


class ProductTestLead(db.Model):
    """Zgłoszenie z formularza Meta dla testowanego produktu — osobno od leadów (lejek, statystyki, alarmy)."""
    __tablename__ = "product_test_leads"
    id = db.Column(db.Integer, primary_key=True)
    product = db.Column(db.String(80), index=True)
    market = db.Column(db.String(2), default="pl")
    meta_lead_id = db.Column(db.String(40), unique=True, nullable=False)
    meta_form_id = db.Column(db.String(40))
    form_name = db.Column(db.String(300))
    ad_name = db.Column(db.String(300))
    campaign_name = db.Column(db.String(300))
    platform = db.Column(db.String(20))
    full_name = db.Column(db.String(200))
    email = db.Column(db.String(200))
    phone = db.Column(db.String(60))
    answers = db.Column(db.Text)  # JSON: [{"pole", "pytanie", "odpowiedz"}] — wszystkie field_data
    meta_created_at = db.Column(db.DateTime)
    received_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    status = db.Column(db.String(20), default="nowy", index=True)
    notes = db.Column(db.Text)
    converted_lead_id = db.Column(db.Integer)


class MetaError(Exception):
    pass


def meta_env(name):
    return (os.environ.get(name) or "").strip()


def meta_leads_on():
    """Funkcja widoczna tylko tam, gdzie ustawiono zmienne META_* (CRM PL)."""
    return any(meta_env(k) for k in ("META_PAGE_TOKEN", "META_APP_SECRET", "META_VERIFY_TOKEN"))


def meta_missing():
    """Czego brakuje do pełnego działania: [(zmienna, do czego)]."""
    need = (("META_APP_SECRET", "sprawdzanie podpisu webhooka (bez niego CRM odrzuca każde powiadomienie)"),
            ("META_VERIFY_TOKEN", "weryfikacja adresu webhooka w aplikacji Meta"),
            ("META_PAGE_TOKEN", "pobieranie danych leadów z Graph API (token strony)"))
    return [(k, why) for k, why in need if not meta_env(k)]


def meta_market():
    return "pl" if "pl" in markets.MARKETS else _default_market()


def meta_graph_version():
    v = meta_env("META_GRAPH_VERSION") or "v26.0"
    return v if v.startswith("v") else "v" + v


def meta_graph(path, params=None, method="GET", what=None):
    """Zapytanie do Graph API tokenem strony. path = ścieżka albo pełny adres „paging.next” (ma już token).
    Błąd → MetaError z czytelnym opisem (bez tokenu)."""
    token = meta_env("META_PAGE_TOKEN")
    if not token:
        raise MetaError("brak META_PAGE_TOKEN w Railway")
    if path.startswith(META_GRAPH_URL + "/"):
        url, query, what = path, None, what or "kolejna strona wyników"
    else:
        url = f"{META_GRAPH_URL}/{meta_graph_version()}/{path.lstrip('/')}"
        query = dict(params or {}, access_token=token)
        what = what or path.split("?")[0]
    try:
        r = requests.request(method, url, params=query, timeout=META_TIMEOUT_S)
    except requests.RequestException as e:
        raise MetaError(f"Graph API ({what}): brak połączenia — {type(e).__name__}") from None
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400 or (isinstance(data, dict) and data.get("error")):
        err = data.get("error") if isinstance(data, dict) else None
        msg = (err or {}).get("message") if isinstance(err, dict) else None
        raise MetaError(f"Graph API ({what}): {msg or f'HTTP {r.status_code}'}"[:400])
    return data if isinstance(data, dict) else {}


def _meta_now():
    """Czas z mikrosekundami — błąd i sukces w tej samej sekundzie da się uporządkować."""
    return datetime.utcnow().isoformat(timespec="microseconds")


def meta_error(text):
    """Błąd do pokazania w zakładce i na „Stan CRM” (ostatnie 20; zapis razem z commitem wołającego)."""
    rows = _setting_json(META_ERRORS_KEY, [])
    rows.insert(0, {"at": _meta_now(), "text": str(text)[:400]})
    set_setting(META_ERRORS_KEY, json.dumps(rows[:20], ensure_ascii=False))


def meta_ok(info):
    """Udane pobranie / webhook — wcześniejsze błędy przestają być alarmem (zostają w historii)."""
    set_setting(META_OK_KEY, json.dumps({"at": _meta_now(), "info": info}, ensure_ascii=False))


def _meta_time(value):
    """created_time z Graph API („2026-12-09T10:00:00+0000”) albo z webhooka (unix) → UTC bez strefy."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            return datetime.fromtimestamp(int(value), timezone.utc).replace(tzinfo=None)
        dt = datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%S%z")
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):
        return None


def _meta_pretty(key):
    """Klucz pytania własnego (np. „jaki_to_event?”) → „Jaki to event?” — gdy nie znamy etykiety z formularza."""
    text = str(key or "").replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else "Pytanie"


def meta_form_info(form_id):
    """Nazwa formularza i etykiety jego pytań (key → label); pamiętane w ustawieniach, żeby nie pytać Meta za każdym razem."""
    form_id = str(form_id or "")
    if not form_id:
        return {"name": "", "labels": {}}
    cache = _setting_json(META_FORMS_KEY, {})
    if isinstance(cache.get(form_id), dict) and cache[form_id].get("q"):
        return cache[form_id]
    info = {"name": (cache.get(form_id) or {}).get("name", ""), "labels": {}, "q": False}
    try:
        data = meta_graph(form_id, {"fields": "name,questions"}, what="formularz")
        info["name"] = data.get("name") or info["name"]
        info["labels"] = {str(q.get("key")): str(q.get("label")) for q in data.get("questions") or []
                          if isinstance(q, dict) and q.get("key") and q.get("label")}
        info["q"] = True
    except MetaError:
        try:  # bez uprawnień do pytań — chociaż nazwa (produkt)
            info["name"] = meta_graph(form_id, {"fields": "name"}, what="formularz").get("name") or info["name"]
        except MetaError as e:
            meta_error(f"Nie udało się odczytać formularza {form_id}: {e}")
    cache[form_id] = info
    set_setting(META_FORMS_KEY, json.dumps(cache, ensure_ascii=False))
    return info


def meta_product(form_id, form_name):
    """Produkt: META_FORM_PRODUCTS (JSON form_id → nazwa), inaczej z nazwy formularza, inaczej „Inny”."""
    raw = meta_env("META_FORM_PRODUCTS")
    try:
        mapping = json.loads(raw) if raw else {}
    except ValueError:
        mapping = {}
    if isinstance(mapping, dict) and str(mapping.get(str(form_id)) or "").strip():
        return str(mapping[str(form_id)]).strip()[:80]
    low = (form_name or "").lower()
    for name in META_KNOWN_PRODUCTS:
        if name.lower() in low:
            return name
    return META_OTHER_PRODUCT


def meta_answers(field_data, labels):
    """field_data → [{"pole", "pytanie" (po polsku), "odpowiedz"}] — wszystkie pola, także standardowe."""
    out = []
    for f in field_data or []:
        if not isinstance(f, dict):
            continue
        key = str(f.get("name") or "")
        vals = [str(v) for v in (f.get("values") or []) if v not in (None, "")]
        out.append({"pole": key, "pytanie": (labels or {}).get(key) or META_FIELD_LABELS.get(key) or _meta_pretty(key),
                    "odpowiedz": ", ".join(vals)})
    return out


def _meta_pick(answers, *keys):
    for a in answers:
        if a["pole"] in keys and a["odpowiedz"]:
            return a["odpowiedz"]
    return ""


def meta_save_lead(data):
    """Lead z Graph API → wiersz product_test_leads (bez commita). Zwraca (wiersz, nowy?). Duplikat (to samo id) → stary."""
    lid = str((data or {}).get("id") or "").strip()[:40]
    if not lid:
        return None, False
    old = ProductTestLead.query.filter_by(meta_lead_id=lid).first()
    if old is not None:
        return old, False
    form_id = str(data.get("form_id") or "")[:40]
    info = meta_form_info(form_id)
    answers = meta_answers(data.get("field_data"), info.get("labels"))
    name = _meta_pick(answers, "full_name") or " ".join(
        x for x in (_meta_pick(answers, "first_name"), _meta_pick(answers, "last_name")) if x)
    t = ProductTestLead(
        product=meta_product(form_id, info.get("name")), market=meta_market(), meta_lead_id=lid, meta_form_id=form_id,
        form_name=(info.get("name") or "")[:300], ad_name=(data.get("ad_name") or "")[:300] or None,
        campaign_name=(data.get("campaign_name") or "")[:300] or None, platform=(data.get("platform") or "")[:20] or None,
        full_name=name[:200] or None, email=_meta_pick(answers, "email", "work_email")[:200] or None,
        phone=_meta_pick(answers, "phone_number", "work_phone_number", "phone")[:60] or None,
        answers=json.dumps(answers, ensure_ascii=False), meta_created_at=_meta_time(data.get("created_time")),
        received_at=datetime.utcnow(), status="nowy")
    db.session.add(t)
    db.session.flush()
    own = [a for a in answers if a["pole"] not in META_CONTACT_KEYS]
    who = t.full_name or t.email or t.phone or "bez danych kontaktowych"
    notify(None, "produkt", f"🧪 Nowy lead z testu: {t.product} — {who}",
           " · ".join(f"{a['pytanie']} {a['odpowiedz']}" for a in own if a["odpowiedz"])[:1000]
           or f"Formularz „{t.form_name or form_id}”")
    return t, True


def _meta_store(data):
    """Zapis jednego leada z własnym commitem (równoległy webhook i pobranie nie robią duplikatu). Zwraca: nowy?"""
    try:
        _t, created = meta_save_lead(data)
        db.session.commit()
        return created
    except _IntegrityError:  # ten sam lead zapisany w tej chwili przez drugą drogę
        db.session.rollback()
        return False


def meta_fetch_lead(leadgen_id):
    """Jeden lead po id (z webhooka) — pobranie z Graph API i zapis. Zwraca: nowy?"""
    leadgen_id = str(leadgen_id or "").strip()
    if not leadgen_id or ProductTestLead.query.filter_by(meta_lead_id=leadgen_id).first() is not None:
        return False
    data = meta_graph(leadgen_id, {"fields": META_LEAD_FIELDS}, what="lead")
    data.setdefault("id", leadgen_id)
    return _meta_store(data)


def _meta_retry_add(ids):
    rows = [i for i in _setting_json(META_RETRY_KEY, []) if i not in ids] + list(ids)
    set_setting(META_RETRY_KEY, json.dumps(rows[-200:]))
    db.session.commit()


def meta_process_webhook(items):
    """Leady z powiadomienia: [{leadgen_id, form_id, …}]. Błąd jednego nie zatrzymuje reszty; nieudane — do ponowienia."""
    new, failed = 0, []
    for item in items:
        try:
            new += meta_fetch_lead(item.get("leadgen_id"))
        except MetaError as e:
            db.session.rollback()
            failed.append(str(item.get("leadgen_id")))
            meta_error(f"Webhook: nie udało się pobrać leada {item.get('leadgen_id')} — {e}")
    if failed:
        _meta_retry_add(failed)
    elif items:
        meta_ok(f"webhook: {len(items)} zgłoszeń, nowych {new}")
    db.session.commit()
    return new


def _meta_webhook_bg(items):
    with app.app_context():
        try:
            meta_process_webhook(items)
        except Exception as e:
            db.session.rollback()
            app.logger.exception("meta_leads_webhook")
            meta_error(f"Webhook: błąd przetwarzania — {type(e).__name__}: {e}")
            db.session.commit()
        finally:
            db.session.remove()


@app.route("/webhook/meta-leads", methods=["GET", "POST"])
def meta_leads_webhook():
    """Webhook Meta Lead Ads: GET = weryfikacja adresu, POST = nowe leady (tylko z poprawnym podpisem)."""
    if request.method == "GET":
        token = meta_env("META_VERIFY_TOKEN")
        if token and request.args.get("hub.mode") == "subscribe" and hmac.compare_digest(
                request.args.get("hub.verify_token", ""), token):
            return request.args.get("hub.challenge", ""), 200, {"Content-Type": "text/plain; charset=utf-8"}
        return "forbidden", 403
    secret = meta_env("META_APP_SECRET")
    if not secret:
        if meta_leads_on():
            meta_error("Odrzucono powiadomienie z Meta: brak META_APP_SECRET w Railway (nie da się sprawdzić podpisu).")
            db.session.commit()
        return "forbidden", 403
    raw = request.get_data()
    good = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(request.headers.get("X-Hub-Signature-256", ""), good):
        meta_error("Odrzucono powiadomienie z Meta: zły podpis X-Hub-Signature-256 (sprawdź META_APP_SECRET).")
        db.session.commit()
        return "bad signature", 403
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        data = {}
    items = []
    for entry in (data.get("entry") or []) if isinstance(data, dict) else []:
        for change in (entry.get("changes") or []) if isinstance(entry, dict) else []:
            value = change.get("value") if isinstance(change, dict) else None
            if isinstance(value, dict) and change.get("field") == "leadgen" and value.get("leadgen_id"):
                items.append({"leadgen_id": str(value["leadgen_id"]), "form_id": str(value.get("form_id") or ""),
                              "page_id": str(value.get("page_id") or entry.get("id") or "")})
    set_setting(META_WEBHOOK_AT_KEY, health.iso(datetime.utcnow()))
    db.session.commit()
    if items:
        if META_WEBHOOK_ASYNC:  # Meta czeka krótko — odpowiadamy od razu, lead pobieramy w tle
            threading.Thread(target=_meta_webhook_bg, args=(items,), daemon=True, name="crm-meta-lead").start()
        else:
            meta_process_webhook(items)
    return "ok", 200


PUBLIC_ENDPOINTS.add("meta_leads_webhook")  # Meta nie loguje się do CRM — chroni podpis z META_APP_SECRET
_MARKET_FREE_ENDPOINTS.add("meta_leads_webhook")


def meta_page():
    """Strona z tokenu (GET /me) — zapamiętana do pokazania w zakładce."""
    page = meta_graph("me", {"fields": "id,name"}, what="strona z tokenu")
    if not page.get("id"):
        raise MetaError("Graph API (strona z tokenu): brak id strony — META_PAGE_TOKEN to nie token strony?")
    set_setting(META_PAGE_KEY, json.dumps({"id": str(page["id"]), "name": page.get("name") or ""}, ensure_ascii=False))
    return page


def meta_fetch_all():
    """Zapas na zgubione webhooki: wszystkie formularze strony i ich leady (od najnowszych, do pierwszej znanej strony
    wyników). Zwraca {"forms", "new"}; błąd Graph API → MetaError."""
    page = meta_page()
    forms = meta_graph(f"{page['id']}/leadgen_forms", {"fields": "id,name,status", "limit": 100},
                       what="formularze strony").get("data") or []
    cache = _setting_json(META_FORMS_KEY, {})
    for f in forms:
        if f.get("id") and str(f["id"]) not in cache:
            cache[str(f["id"])] = {"name": f.get("name") or "", "labels": {}, "q": False}
    set_setting(META_FORMS_KEY, json.dumps(cache, ensure_ascii=False))
    new = 0
    for f in forms:
        if not f.get("id"):
            continue
        path, params = f"{f['id']}/leads", {"fields": META_LEAD_FIELDS, "limit": 100}
        for _ in range(META_MAX_PAGES):
            data = meta_graph(path, params, what=f"leady formularza „{f.get('name') or f['id']}”")
            rows = data.get("data") or []
            fresh = 0
            for row in rows:
                if isinstance(row, dict):
                    row.setdefault("form_id", f["id"])
                    fresh += _meta_store(row)
            new += fresh
            nxt = (data.get("paging") or {}).get("next")
            if not rows or not nxt or not fresh:  # cała strona już znana → starsze też
                break
            path, params = nxt, None
    retry = _setting_json(META_RETRY_KEY, [])
    left = []
    for lid in retry:
        try:
            new += meta_fetch_lead(lid)
        except MetaError:
            db.session.rollback()
            left.append(lid)
    set_setting(META_RETRY_KEY, json.dumps(left))
    set_setting(META_FETCH_AT_KEY, health.iso(datetime.utcnow()))
    meta_ok(f"pobranie: {len(forms)} formularzy, nowych {new}")
    db.session.commit()
    return {"forms": len(forms), "new": new, "page": page.get("name") or page.get("id")}


def meta_subscription():
    """Aktualny stan subskrypcji strony (GET /{strona}/subscribed_apps) — zapamiętany do pokazania."""
    page = meta_page()
    apps = meta_graph(f"{page['id']}/subscribed_apps", what="subskrypcje strony").get("data") or []
    state = {"at": health.iso(datetime.utcnow()), "page": page.get("name") or page["id"],
             "apps": [{"name": a.get("name") or a.get("id") or "?", "fields": a.get("subscribed_fields") or []}
                      for a in apps if isinstance(a, dict)]}
    state["leadgen"] = any("leadgen" in a["fields"] for a in state["apps"])
    set_setting(META_SUBS_KEY, json.dumps(state, ensure_ascii=False))
    db.session.commit()
    return state


def meta_leads_status():
    """Stan dla zakładki i strony „Stan CRM” (bez zapytań do Meta)."""
    if not meta_leads_on():
        return {"on": False}
    try:
        errors, ok = _setting_json(META_ERRORS_KEY, [])[:8], _setting_json(META_OK_KEY, {})
        return {"on": True, "missing": meta_missing(), "errors": errors, "ok": ok,
                "failing": bool(errors) and errors[0].get("at", "") > ok.get("at", ""),
                "webhook_at": get_setting(META_WEBHOOK_AT_KEY), "fetch_at": get_setting(META_FETCH_AT_KEY),
                "page": _setting_json(META_PAGE_KEY, {}), "subs": _setting_json(META_SUBS_KEY, {}),
                "retry": len(_setting_json(META_RETRY_KEY, []))}
    except Exception:
        db.session.rollback()
        return {"on": True, "missing": meta_missing(), "errors": [], "ok": {}, "failing": False, "page": {},
                "subs": {}, "retry": 0}


def product_tests_badge():
    """Licznik w menu: nowe zgłoszenia z testów (jeszcze bez kontaktu)."""
    try:
        return ProductTestLead.query.filter_by(status="nowy").count() if meta_leads_on() else 0
    except Exception:
        db.session.rollback()
        return 0


app.jinja_env.globals.update(meta_leads_on=meta_leads_on, meta_leads_status=meta_leads_status,
                             product_tests_badge=product_tests_badge)


def _pt_guard():
    if not meta_leads_on():
        abort(404)


def _pt_is_board(user):
    return team_role(user)["key"] == "zarzad"


def _pt_counts(rows):
    """Liczniki na produkt: dziś / 7 dni / razem (dzień lokalny)."""
    today = to_local(datetime.utcnow()).date()
    out = {}
    for product, received in rows:
        c = out.setdefault(product or META_OTHER_PRODUCT, {"dzis": 0, "tydzien": 0, "razem": 0})
        c["razem"] += 1
        day = to_local(received).date() if received else None
        if day == today:
            c["dzis"] += 1
        if day and (today - day).days < 7:
            c["tydzien"] += 1
    return dict(sorted(out.items()))


@app.route("/crm/testy-produktow")
def crm_product_tests():
    _pt_guard()
    user = get_current_user(request)
    msg = request.args.get("msg", "")
    if meta_env("META_PAGE_TOKEN") and _claim_every(META_FETCH_CLAIM_KEY, META_FETCH_EVERY_S):
        try:  # zapas na zgubione webhooki — samo pobranie, nie częściej niż co 5 minut
            res = meta_fetch_all()
            if res["new"]:
                msg = msg or f"Pobrano z Meta {res['new']} nowych zgłoszeń."
        except MetaError as e:
            db.session.rollback()
            meta_error(f"Pobranie z Meta (przy otwarciu zakładki): {e}")
            db.session.commit()
    product = request.args.get("produkt", "")
    status = request.args.get("status", "")
    q = ProductTestLead.query
    if product:
        q = q.filter(ProductTestLead.product == product)
    if status in META_STATUSES:
        q = q.filter(ProductTestLead.status == status)
    rows = q.order_by(ProductTestLead.received_at.desc(), ProductTestLead.id.desc()).limit(300).all()
    for t in rows:
        try:
            t.answer_list = json.loads(t.answers or "[]")
        except ValueError:
            t.answer_list = []
    counts = _pt_counts(db.session.query(ProductTestLead.product, ProductTestLead.received_at).all())
    return render_template(
        "crm/testy_produktow.html", user=user, rows=rows, counts=counts, product=product, status=status,
        statuses=META_STATUSES, st=meta_leads_status(), msg=msg, board=_pt_is_board(user), to_local=to_local,
        field_keys=set(META_CONTACT_KEYS), health_fmt=lambda ts: health.fmt(health.parse(ts)),
        callback=(public_base_url() or request.host_url.rstrip("/")) + url_for("meta_leads_webhook"),
        status_counts={k: ProductTestLead.query.filter_by(status=k).count() for k in META_STATUSES})


def _pt_back(msg="", anchor=None):
    """Powrót do zakładki z tymi samymi filtrami (produkt, status) i komunikatem."""
    args = {k: v for k, v in (("produkt", request.form.get("produkt", "")), ("status", request.form.get("filtr", "")))
            if v}
    if msg:
        args["msg"] = msg
    return redirect(url_for("crm_product_tests", **args) + (f"#t{anchor}" if anchor else ""))


@app.route("/crm/testy-produktow/pobierz", methods=["POST"])
def crm_product_tests_fetch():
    _pt_guard()
    try:
        res = meta_fetch_all()
        msg = f"Pobrano z Meta: strona {res['page']}, formularzy {res['forms']}, nowych zgłoszeń {res['new']}."
    except MetaError as e:
        db.session.rollback()
        meta_error(f"Pobranie z Meta: {e}")
        db.session.commit()
        msg = f"Nie udało się pobrać z Meta: {e}"
    return _pt_back(msg)


@app.route("/crm/testy-produktow/polacz", methods=["POST"])
def crm_product_tests_connect():
    """Zarząd: podpięcie strony do aplikacji (subscribed_apps, pole leadgen) — bez tego Meta nie wysyła webhooków."""
    _pt_guard()
    if not _pt_is_board(get_current_user(request)):
        abort(403)
    try:
        page = meta_page()
        res = meta_graph(f"{page['id']}/subscribed_apps", {"subscribed_fields": "leadgen"}, method="POST",
                         what="połączenie strony z aplikacją")
        state = meta_subscription()
        msg = (f"Strona {state['page']} połączona z CRM — Meta wysyła nowe leady na webhook." if res.get("success")
               and state["leadgen"] else f"Meta odpowiedziała: {json.dumps(res, ensure_ascii=False)[:200]}; "
               f"subskrypcja leadgen: {'jest' if state['leadgen'] else 'brak'}.")
    except MetaError as e:
        db.session.rollback()
        meta_error(f"Połączenie strony z CRM: {e}")
        db.session.commit()
        msg = f"Nie udało się połączyć strony: {e}"
    return _pt_back(msg)


@app.route("/crm/testy-produktow/sprawdz", methods=["POST"])
def crm_product_tests_check():
    """Odczyt aktualnej subskrypcji strony (bez zmian po stronie Meta)."""
    _pt_guard()
    try:
        state = meta_subscription()
        msg = (f"Strona {state['page']}: subskrypcja leadgen {'aktywna' if state['leadgen'] else 'NIEAKTYWNA'}"
               f" ({len(state['apps'])} aplikacji).")
    except MetaError as e:
        db.session.rollback()
        meta_error(f"Sprawdzenie subskrypcji: {e}")
        db.session.commit()
        msg = f"Nie udało się sprawdzić subskrypcji: {e}"
    return _pt_back(msg)


def _pt_or_404(tid):
    _pt_guard()
    t = db.session.get(ProductTestLead, tid)
    if t is None:
        abort(404)
    return t


@app.route("/crm/testy-produktow/<int:tid>", methods=["POST"])
def crm_product_test_update(tid):
    t = _pt_or_404(tid)
    st = request.form.get("status")
    if st in META_STATUSES and st != "przeniesiony" and t.status != "przeniesiony":
        t.status = st
    if "notes" in request.form:
        t.notes = (request.form.get("notes") or "").replace("\r\n", "\n").strip()[:4000] or None
    db.session.commit()
    return _pt_back(anchor=t.id)


def product_test_to_lead(t, user):
    """Zgłoszenie z testu → zwykły lead (źródło „Meta – {produkt} (test)”, odpowiedzi w notatkach). Drugi raz nie tworzy."""
    if t.converted_lead_id and db.session.get(Lead, t.converted_lead_id) is not None:
        return db.session.get(Lead, t.converted_lead_id), False
    try:
        answers = json.loads(t.answers or "[]")
    except ValueError:
        answers = []
    when = to_local(t.meta_created_at or t.received_at)
    head = (f"🧪 Test produktu {t.product} — formularz Meta „{t.form_name or t.meta_form_id}”"
            + (f", kampania „{t.campaign_name}”" if t.campaign_name else "") + (f", reklama „{t.ad_name}”" if t.ad_name else "")
            + (f", {t.platform}" if t.platform else "") + (f", {when:%d.%m.%Y %H:%M}" if when else ""))
    lines = [head] + [f"{a.get('pytanie')}: {a.get('odpowiedz')}" for a in answers
                      if a.get("pole") not in META_CONTACT_KEYS and a.get("odpowiedz")]
    if t.notes:
        lines.append(f"Notatka z testu: {t.notes}")
    firm = _meta_pick([a for a in answers if isinstance(a, dict)], "company_name")
    city = _meta_pick([a for a in answers if isinstance(a, dict)], "city")
    lead = Lead(company=(firm or t.full_name or t.email or t.phone or f"{t.product} — lead z Meta")[:200],
                contact_name=t.full_name, contact_email=t.email, contact_phone=t.phone, location=city[:200] or None,
                source=f"Meta – {t.product} (test)"[:100], notes="\n".join(lines), market=meta_market(),
                stage="Nowy", assigned_to=user["id"])
    if t.status in ("w_kontakcie", "oferta"):  # kontakt już był — lead nie wpada do alarmu „bez kontaktu”
        lead.handled_at, lead.handled_by, lead.handled_how = datetime.utcnow(), user["id"], "test produktu"
    db.session.add(lead)
    db.session.flush()
    db.session.add(StageHistory(lead_id=lead.id, from_stage=None, to_stage="Nowy", changed_by=user["id"]))
    t.status, t.converted_lead_id = "przeniesiony", lead.id
    return lead, True


@app.route("/crm/testy-produktow/<int:tid>/przenies", methods=["POST"])
def crm_product_test_convert(tid):
    t = _pt_or_404(tid)
    lead, _created = product_test_to_lead(t, get_current_user(request))
    db.session.commit()
    return redirect(url_for("crm_lead_detail", lead_id=lead.id))
