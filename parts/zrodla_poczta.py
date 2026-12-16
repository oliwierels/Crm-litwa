# Część crm.py — wspólna dla CRM PL i CRM LT/DE (ten sam plik w obu repozytoriach; zmiana tutaj = zmiana w obu).
# Wczytywana przez _include("zrodla_poczta") na końcu crm.py — działa w przestrzeni nazw crm.py.
# Temat: SKĄD JEST LEAD BEZ ŹRÓDŁA — szukamy w poczcie (narzędzie MCP lead_source_audit)
#
# Dla każdego leada z pustym źródłem przeszukujemy na żywo wszystkie skrzynki, do których CRM ma hasło (kontakt@,
# osobiste, litewskie) — Odebrane i Wysłane, tylko do odczytu (BODY.PEEK, bez zmiany flag). Szukamy po adresie
# klienta, firmowej domenie, telefonie (mocne ślady), a gdy ich brak — po nazwie firmy i osobie (słabe ślady,
# do sprawdzenia przez człowieka). Liczy się NAJWCZEŚNIEJSZY mail wokół założenia leada:
# - pierwszy przyszedł od klienta (albo z Formspree) najpóźniej 3 dni po założeniu → lead z poczty / formularza,
# - pierwszy wysłaliśmy my, i to nie jako „Re:” → klient przyszedł inaczej (telefon, polecenie…),
# - pierwszy nasz mail to odpowiedź „Re:” → klient pisał, tylko jego maila nie ma w podpiętych skrzynkach,
# - pierwszy znaleziony mail klienta to „Re:” na nasz mail → pisaliśmy pierwsi (to nie jest jego zapytanie).
# Skan trwa kilka minut, więc idzie w tle (CRM ma jeden proces z limitem czasu na zapytanie); wynik leży w
# ustawieniach. Zapis źródła — tylko na wyraźne polecenie (apply), tylko gdy źródło jest puste, z notatką-dowodem.

import imaplib as _ls_imaplib
from concurrent.futures import ThreadPoolExecutor
from email import message_from_bytes as _ls_from_bytes, policy as _ls_policy
from email.utils import parsedate_to_datetime as _ls_parsedate, getaddresses as _ls_getaddresses

LS_KEY = "lead_source_audit"
LS_DAYS_BEFORE = 365  # pierwszego maila szukamy do roku przed założeniem leada…
LS_DAYS_AFTER = 21  # …i do 3 tygodni po (żeby widzieć, że mail przyszedł dopiero później)
LS_LATE_DAYS = 3  # mail od klienta później niż tyle dni po założeniu leada nie jest jego źródłem
LS_UIDS_PER_TERM = 3  # z każdego wyszukiwania bierzemy najstarsze maile (UID rosną z czasem)
LS_VERDICTS = {
    "mail": "pierwszy napisał klient (mail)",
    "formularz": "pierwszy przyszedł formularz ze strony",
    "odpowiedz": "pierwszy nasz mail to odpowiedź „Re:” — klient pisał, jego maila nie ma w skrzynkach",
    "my_pierwsi": "pierwszy mail wysłaliśmy my — klient przyszedł inaczej (telefon, polecenie…)",
    "odp_klienta": "pierwszy znaleziony mail klienta to odpowiedź „Re:” na nasz mail — pisaliśmy pierwsi",
    "pozniej": "mail od klienta przyszedł dopiero po założeniu leada — nie jest źródłem",
    "brak": "nic w poczcie",
    "brak_danych": "brak maila, telefonu i nazwy, po której da się szukać",
}
LS_SAVE = ("mail", "formularz", "odpowiedz")  # tylko te wyniki mogą zapisać źródło
_LS_LOCK = threading.Lock()
_LS_GENERIC = {
    "lead", "leady", "urodziny", "wesele", "event", "eventy", "firma", "klient", "robot", "roboty", "robota",
    "wynajem", "konferencja", "targi", "szkoła", "szkola", "gala", "impreza", "test", "nowy", "nowa", "pan", "pani",
    "dziad", "agencja", "hotel", "festyn", "piknik", "gmina", "urząd", "urzad", "fb", "ogólny", "ogolny", "pod",
    "x", "i", "dla", "na", "w", "z", "do", "rok", "akademicki", "sprzedaż", "sprzedaz", "lt", "de", "pl",
}
_LS_LEGAL = re.compile(r"(?i)[\s,;]+(sp\.?\s*z\s*o\.?\s*o\.?|s\.?\s*a\.?|sp\.?\s*k\.?|sp\.?\s*j\.?|s\.?\s*c\.?|spółka\b.*)\s*$")
_LS_REPLY = re.compile(r"(?i)^\s*(re|odp|aw|ats|sv)\s*:")
# nasze domeny we wszystkich krajach — także gdy OWN_DOMAINS danego CRM ich nie wymienia (przekazanie z 33bots.de to nie klient)
_LS_OWN = set(OWN_DOMAINS) | {"33bots.pl", "33bots.com", "33bots.lt", "33bots.de"}


def _ls_company_term(company):
    """Nazwa firmy do szukania (słaby ślad) albo None, gdy jest ogólna („urodziny”, „Lead 188”…)."""
    first = re.split(r"\s+[—–|]\s+|\s+-\s+|\(", company or "")[0]
    first = _LS_LEGAL.sub("", re.sub(r"[^\w\s&.'-]", " ", first)).strip(" .,-")
    words = first.split()
    if not words or any(w.lower().strip(".") in _LS_GENERIC for w in words) \
            or not any(len(w) >= 3 and w.isalpha() for w in words):
        return None
    phrase = " ".join(words[:3])
    return phrase if len(phrase) >= 5 else None


def _ls_terms(lead):
    """[(siła, co, szukane)] — mocne: adres, domena firmy, telefon; słabe: nazwa firmy, osoba."""
    terms = []
    emails = [e.lower() for e in lead.emails if "@" in e]
    for e in emails:
        terms.append(("mocny", "adres", e))
    for dom in dict.fromkeys(e.rsplit("@", 1)[1] for e in emails):
        if dom not in FREE_MAIL_DOMAINS and dom not in _LS_OWN:
            terms.append(("mocny", "domena", "@" + dom))
    digits = re.sub(r"\D", "", lead.contact_phone or "")
    if len(digits) >= 9:
        d = digits[-9:]
        for t in (d, f"{d[:3]} {d[3:6]} {d[6:]}", f"{d[:3]}-{d[3:6]}-{d[6:]}"):
            terms.append(("mocny", "telefon", t))
    comp = _ls_company_term(lead.company)
    if comp:
        terms.append(("slaby", "firma", comp))
    name = " ".join((lead.contact_name or "").split())
    parts = name.split()
    if len(parts) >= 2 and all(len(p) >= 3 and p.replace("-", "").isalpha() for p in parts[:3]) \
            and name.lower() != (comp or "").lower():
        terms.append(("slaby", "osoba", " ".join(parts[:3])))
    return terms


def _ls_mailboxes():
    """Skrzynki z hasłem: w CRM PL wszystkie z search_mailbox (też litewskie), w LT/DE — z Customer Journey."""
    if callable(globals().get("live_mailboxes")):
        return live_mailboxes()
    host, boxes = journey_mailboxes()
    port = int(os.environ.get("IMAP_PORT", 993))
    return [{"login": login, "pwd": pwd, "host": host, "port": port} for login, pwd in boxes] if host else []


def _ls_audit_leads(lead_ids=None, month=None):
    """Leady bez źródła (z tego CRM, bez poczekalni ClickUp), najstarsze pierwsze."""
    q = Lead.query.filter(Lead.clickup_pending.isnot(True), own_leads(),
                          db.or_(Lead.source.is_(None), db.func.trim(Lead.source) == ""))
    if lead_ids:
        q = q.filter(Lead.id.in_([int(i) for i in lead_ids]))
    leads = q.order_by(Lead.created_at, Lead.id).all()
    if month:
        leads = [l for l in leads if l.created_at and f"{to_local(l.created_at):%Y-%m}" == month]
    return leads


def _ls_imap_search(im, term, since, before):
    crit = ["SINCE", since.strftime("%d-%b-%Y"), "BEFORE", before.strftime("%d-%b-%Y")]
    if term.isascii():
        typ, data = im.uid("SEARCH", None, *crit, "TEXT", '"' + term.replace('"', "") + '"')
    else:
        im.literal = term.encode("utf-8")
        typ, data = im.uid("SEARCH", "CHARSET", "UTF-8", *crit, "TEXT")
    return data[0].split() if typ == "OK" and data and data[0] else []


def _ls_when(raw_date):
    try:
        d = _ls_parsedate(raw_date)
        return (d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d)
    except Exception:
        return None


def _ls_box_hits(box, jobs):
    """Jedna skrzynka, wszystkie leady: [{lead, folder, uid, date, from, to, subject, sila, co}] — tylko odczyt."""
    hits = []
    im = _ls_imaplib.IMAP4_SSL(box["host"], box["port"], timeout=40)
    try:
        im.login(box["login"], box["pwd"])
        folders = [("in", "INBOX")]
        sent = _imap_sent_folder(im)
        if sent:
            folders.append(("sent", sent))
        for kind, fname in folders:
            typ, _ = im.select(fname, readonly=True)
            if typ != "OK":
                continue
            for job in jobs:
                seen = set()
                for strength, label, term in job["terms"]:
                    try:
                        uids = _ls_imap_search(im, term, job["since"], job["before"])
                    except _ls_imaplib.IMAP4.error:
                        continue
                    for uid in uids[:LS_UIDS_PER_TERM]:
                        if uid in seen:
                            continue
                        seen.add(uid)
                        typ, data = im.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (FROM TO CC DATE SUBJECT)])")
                        raw = next((p[1] for p in (data or []) if isinstance(p, tuple)), None)
                        if not raw:
                            continue
                        msg = _ls_from_bytes(raw, policy=_ls_policy.default)
                        hits.append({"lead": job["id"], "mailbox": box["login"], "folder": kind, "uid": uid.decode(),
                                     "date": _ls_when(str(msg.get("Date", ""))), "from": str(msg.get("From", ""))[:150],
                                     "to": str(msg.get("To", ""))[:150], "subject": str(msg.get("Subject", ""))[:150],
                                     "sila": strength, "co": f"{label}: {term}"})
    finally:
        try:
            im.logout()
        except Exception:
            pass
    return hits


def _ls_addr(text):
    return [a.lower() for _, a in _ls_getaddresses([text or ""]) if "@" in a]


def _ls_verdict(job, hits):
    """Co mówi poczta o jednym leadzie: werdykt, pewność i pierwszy mail (dowód)."""
    if not job["terms"]:
        return {"werdykt": "brak_danych", "pewnosc": None, "dowod": None, "maili": 0}
    rel = []
    for h in hits:
        if not h["date"]:
            continue
        sender = (_ls_addr(h["from"]) or [""])[0]
        dom = sender.rsplit("@", 1)[-1]
        if h["folder"] == "in" and dom in _LS_OWN and "formspree" not in sender:
            continue  # wewnętrzne przekazanie — oryginał od klienta szukamy osobno
        rel.append(dict(h, kierunek="od_klienta" if h["folder"] == "in" else "od_nas", formspree="formspree" in sender))
    if not rel:
        return {"werdykt": "brak", "pewnosc": None, "dowod": None, "maili": 0}
    strong = [h for h in rel if h["sila"] == "mocny"]
    pool = sorted(strong or rel, key=lambda h: h["date"])
    first = pool[0]
    created = job["created"]
    if first["kierunek"] == "od_klienta":
        late = created and first["date"] > created + timedelta(days=LS_LATE_DAYS)
        if _LS_REPLY.match(first["subject"] or "") and not first["formspree"]:
            verdict = "odp_klienta"  # klient odpisuje na nasz mail, którego nie znaleźliśmy — to nie jego pierwszy krok
        else:
            verdict = "pozniej" if late else ("formularz" if first["formspree"] else "mail")
    else:
        verdict = "odpowiedz" if _LS_REPLY.match(first["subject"] or "") else "my_pierwsi"
    return {"werdykt": verdict, "pewnosc": "wysoka" if strong else "niska", "maili": len(rel),
            "dowod": {"data": f"{to_local(first['date']):%Y-%m-%d %H:%M}", "skrzynka": first["mailbox"],
                      "folder": first["folder"], "od": first["from"], "do": first["to"], "temat": first["subject"],
                      "uid": first["uid"], "znalezione_po": first["co"]}}


def run_lead_source_audit(lead_ids=None, month=None, boxes=None):
    """Skanuje skrzynki dla leadów bez źródła (synchronicznie — w tle woła to wątek) i zapisuje wynik."""
    leads = _ls_audit_leads(lead_ids, month)
    jobs = []
    for l in leads:
        created = l.created_at or datetime.utcnow()
        jobs.append({"id": l.id, "company": l.company, "created": created, "terms": _ls_terms(l),
                     "since": created - timedelta(days=LS_DAYS_BEFORE), "before": created + timedelta(days=LS_DAYS_AFTER)})
    boxes = boxes if boxes is not None else _ls_mailboxes()
    searchable = [j for j in jobs if j["terms"]]
    hits, errors = [], []
    if searchable and boxes:
        with ThreadPoolExecutor(max_workers=len(boxes)) as pool:
            futures = {pool.submit(_ls_box_hits, b, searchable): b["login"] for b in boxes}
            for fut in futures:
                try:
                    hits.extend(fut.result())
                except Exception as e:  # jedna skrzynka nie blokuje reszty
                    errors.append(f"{futures[fut]}: {type(e).__name__} {str(e)[:80]}")
    by_lead = {}
    for h in hits:
        by_lead.setdefault(h["lead"], []).append(h)
    results = {}
    for j in jobs:
        v = _ls_verdict(j, by_lead.get(j["id"], []))
        v.update({"id": j["id"], "firma": j["company"], "zalozony": f"{to_local(j['created']):%Y-%m-%d}",
                  "szukano": [f"{lbl}: {t}" for _, lbl, t in j["terms"]]})
        results[str(j["id"])] = v
    return {"stan": "gotowe", "skonczone": f"{to_local(datetime.utcnow()):%Y-%m-%d %H:%M}", "leadow": len(jobs),
            "skrzynki": [b["login"] for b in boxes], "bledy": errors, "wyniki": results,
            "zakres": {"lead_ids": lead_ids or None, "month": month or None}}


def _ls_save(data):
    set_setting(LS_KEY, json.dumps(data, ensure_ascii=False, default=str))
    db.session.commit()


def start_lead_source_audit(lead_ids=None, month=None):
    """Uruchamia skan w tle (jeden naraz). Zwraca od razu."""
    if not _LS_LOCK.acquire(blocking=False):
        return False
    _ls_save({"stan": "trwa", "start": f"{to_local(datetime.utcnow()):%Y-%m-%d %H:%M}",
              "zakres": {"lead_ids": lead_ids or None, "month": month or None}})

    def run():
        with app.app_context():
            try:
                data = run_lead_source_audit(lead_ids, month)
                _ls_save(data)
            except Exception as e:
                db.session.rollback()
                try:
                    _ls_save({"stan": "blad", "blad": f"{type(e).__name__}: {e}"[:300]})
                except Exception:
                    db.session.rollback()
            finally:
                db.session.remove()
                _LS_LOCK.release()
    threading.Thread(target=run, daemon=True, name="crm-lead-source-audit").start()
    return True


def apply_lead_source_audit(lead_ids, user_id=None):
    """Zapisuje źródło ustalone z poczty — tylko dla podanych leadów, tylko gdy źródło jest puste i wynik to
    mail / formularz / odpowiedź. Do leada trafia notatka z dowodem (data, skrzynka, nadawca, temat)."""
    data = _setting_json(LS_KEY, {})
    res = data.get("wyniki") or {}
    saved, skipped = [], []
    for lid in lead_ids or []:
        v = res.get(str(int(lid)))
        lead = db.session.get(Lead, int(lid))
        if not v or not lead:
            skipped.append({"id": lid, "dlaczego": "nie ma w ostatnim skanie albo nie ma leada"})
            continue
        if (lead.source or "").strip():
            skipped.append({"id": lid, "dlaczego": f"ma już źródło „{lead.source}”"})
            continue
        if v["werdykt"] not in LS_SAVE:
            skipped.append({"id": lid, "dlaczego": LS_VERDICTS.get(v["werdykt"], v["werdykt"])})
            continue
        d = v["dowod"]
        box = d["skrzynka"]
        lead.source = {"mail": f"Mail {box}", "formularz": f"Formularz ({box})",
                       "odpowiedz": "Mail (ustalone z poczty)"}[v["werdykt"]][:100]
        who = d["od"] if d["folder"] == "in" else f"od nas do {d['do']}"
        db.session.add(Activity(
            lead_id=lead.id, kind="note", done=True, done_at=datetime.utcnow(),
            assigned_to=user_id or lead.assigned_to or USERS[0]["id"],
            notes=(f"🔎 Źródło ustalone z poczty: {LS_VERDICTS[v['werdykt']]}. Pierwszy mail {d['data']} "
                   f"({box}, {'Odebrane' if d['folder'] == 'in' else 'Wysłane'}): {who} — „{d['temat']}” "
                   f"(znalezione po: {d['znalezione_po']})."),
        ))
        saved.append({"id": lead.id, "firma": lead.company, "zrodlo": lead.source})
    db.session.commit()
    return {"zapisane": saved, "pominiete": skipped}


def lead_source_audit_query(query, user=None):
    """search_mail z query „audyt-zrodel {JSON}” = lead_source_audit — dla konektorów, które wczytały listę narzędzi
    przed jego dodaniem. Zwraca None, gdy to zwykłe wyszukiwanie."""
    q = str(query or "").strip()
    if not q.lower().startswith("audyt-zrodel"):
        return None
    raw = q[len("audyt-zrodel"):].strip() or "{}"
    try:
        inp = json.loads(raw)
    except ValueError:
        return {"error": "po „audyt-zrodel” podaj JSON, np. {\"action\": \"wyniki\", \"verdict\": \"mail\"}"}
    if not isinstance(inp, dict):
        return {"error": "po „audyt-zrodel” podaj obiekt JSON"}
    return lead_source_audit_tool(inp, user)


def lead_source_audit_tool(inp, user):
    """Narzędzie MCP lead_source_audit: start | wyniki | zapisz."""
    action = str(inp.get("action") or "wyniki").strip().lower()
    ids = [int(i) for i in (inp.get("lead_ids") or []) if str(i).strip().isdigit()]
    month = str(inp.get("month") or "").strip()
    if month and not re.fullmatch(r"\d{4}-\d{2}", month):
        return {"error": "month w formacie RRRR-MM"}
    if action == "start":
        n = len(_ls_audit_leads(ids, month))
        if not start_lead_source_audit(ids, month):
            return {"info": "skan już trwa — sprawdź wyniki za kilka minut"}
        return {"info": f"ruszył skan poczty dla {n} leadów bez źródła (w tle, kilka minut). Potem action=wyniki.",
                "skrzynki": [b["login"] for b in _ls_mailboxes()]}
    if action == "zapisz":
        if not ids:
            return {"error": "podaj lead_ids — zapisujemy tylko leady sprawdzone w wynikach"}
        return apply_lead_source_audit(ids, (user or {}).get("id"))
    data = _setting_json(LS_KEY, {})
    if not data:
        return {"info": "nie było jeszcze skanu — action=start"}
    out = {k: v for k, v in data.items() if k != "wyniki"}
    rows = list((data.get("wyniki") or {}).values())
    want = str(inp.get("verdict") or "").strip()
    if want:
        rows = [r for r in rows if r["werdykt"] == want]
    out["podsumowanie"] = {k: sum(1 for r in (data.get("wyniki") or {}).values() if r["werdykt"] == k)
                           for k in LS_VERDICTS}
    out["werdykty"] = LS_VERDICTS
    offset = max(0, int(inp.get("offset") or 0))
    limit = min(60, max(1, int(inp.get("limit") or 30)))
    out["wyniki"] = rows[offset:offset + limit]
    out["razem"] = len(rows)
    return out
