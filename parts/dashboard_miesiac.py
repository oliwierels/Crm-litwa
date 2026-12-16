# Część crm.py — wspólna dla CRM PL i CRM LT/DE (ten sam plik w obu repozytoriach; zmiana tutaj = zmiana w obu).
# Wczytywana przez _include("dashboard_miesiac") na końcu crm.py — działa w przestrzeni nazw crm.py.
# Temat: DASHBOARD MIESIĄCA — najprostszy obraz miesiąca dla całego zespołu (pierwsza pozycja w menu)
#
# Na każdy miesiąc (także archiwalne) to samo, bez zbędnych danych:
# - ile leadów wpadło i skąd: ✦ z poczty / strony (formularz, mail, dawne ręczne „SEO”), reklamy (ClickUp / Meta),
#   inne (telefon, polecenie…) i bez źródła — plus jawna rozpiska: jakie źródło wpisano w leadach i jak je policzyliśmy,
# - ile zamknęliśmy (wygrane i stracone w tym miesiącu — jak w Statystykach: wg obecnego etapu leada i daty zamknięcia),
# - skuteczność: wygrane w miesiącu na leady, które w nim wpadły — czy mało wygranych to mało leadów, czy gorzej zamykamy,
# - ile z leadów tego miesiąca jest już wygranych (według źródła).
# Liczymy tylko leady tego CRM (bez poczekalni ClickUp i bez kopii wygranych z drugiego CRM). Nic nie zapisuje.

DM_MONTH_NAMES = ("Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec", "Lipiec", "Sierpień", "Wrzesień",
                  "Październik", "Listopad", "Grudzień")
DM_MAX_MONTHS = 24  # archiwum: najwyżej tyle ostatnich miesięcy
DM_AVG_MONTHS = 6  # skuteczność porównujemy ze średnią z tylu poprzednich miesięcy
DM_KINDS = (("form", "Formularz na stronie (Formspree)"), ("mail", "Mail (kontakt@ i zwykły)"),
            ("seo", "Strona / SEO (wpisane ręcznie)"), ("ads", "Reklamy (ClickUp / Meta)"),
            ("inne", "Inne (telefon, polecenie, targi…)"), ("brak", "Bez źródła (nikt nie wpisał)"))
DM_MAIL_KINDS = ("form", "mail", "seo")  # razem „✦ z poczty / strony” — klient sam przyszedł do nas przez stronę
DM_NO_SOURCE_LIST = 40  # tyle leadów „bez źródła” pokazujemy z linkiem, żeby ktoś je uzupełnił

# Źródło wpisane w leadzie decyduje (to pierwszy kanał — gdy ten sam klient przyjdzie potem też z ClickUp, import
# tylko dopina zadanie, a źródła nie zmienia). Dopiero puste źródło uzupełniamy twardym śladem: zadanie z ClickUp
# albo mail z kontakt@, z którego automat założył leada. Przed automatem poczty (lato 2026) leady ze strony
# wpisywano ręcznie jako „SEO” — to też klient, który sam do nas napisał lub zadzwonił ze strony.
_DM_ADS = re.compile(r"(?i)clickup|\bmeta\b|facebook|\bfb\b|instagram|reklam|\bads\b|tik ?tok|adwords")
_DM_SEO = re.compile(r"(?i)\bseo\b|google|stron[aąeiyę]|www|wyszukiw")


def _dm_kind(lead, inbox_ids=()):
    """Źródło leada na dashboardzie: form | mail | seo (razem „z poczty / strony”) | ads | inne | brak."""
    src = (lead.source or "").strip()
    if src:
        if is_direct_lead(src):
            return "form" if direct_label(src) == "Formularz" else "mail"
        if _DM_ADS.search(src):
            return "ads"
        if _DM_SEO.search(src):
            return "seo"
        return "inne"
    if lead.clickup_task_id:
        return "ads"
    if lead.id in inbox_ids:
        return "mail"
    return "brak"


def _dm_source_text(lead, kind):
    """Co faktycznie jest w leadzie — do rozpiski „skąd te liczby”."""
    src = " ".join((lead.source or "").split())[:60]
    if src:
        return src
    return {"ads": "(puste) + zadanie z ClickUp", "mail": "(puste) + mail z kontakt@"}.get(kind, "(puste)")


DM_AUDIT_LABELS = {  # wynik sprawdzenia poczty przy leadach bez źródła (narzędzie lead_source_audit)
    "mail": "✉️ w poczcie: pisał klient — zapisz źródło", "formularz": "✉️ w poczcie: formularz — zapisz źródło",
    "odpowiedz": "✉️ w poczcie: klient pisał (nasz „Re:”) — zapisz źródło",
    "my_pierwsi": "poczta: pierwszy pisaliśmy my", "odp_klienta": "poczta: pierwszy pisaliśmy my",
    "pozniej": "poczta: mail dopiero po założeniu", "brak": "poczta: nic nie ma", "brak_danych": "brak maila i telefonu",
}


def _dm_audit():
    """{id leada: werdykt} z ostatniego sprawdzenia poczty i kiedy skończone (albo pusto)."""
    data = _setting_json(globals().get("LS_KEY", "lead_source_audit"), {})
    if not isinstance(data, dict):
        return {}, None
    res = {}
    for k, v in (data.get("wyniki") or {}).items():
        if str(k).isdigit() and isinstance(v, dict) and v.get("werdykt") in DM_AUDIT_LABELS:
            res[int(k)] = v["werdykt"]
    return res, data.get("skonczone")


def _dm_inbox_lead_ids():
    """Leady założone automatem z maila na kontakt@ — twardy ślad, że przyszły pocztą."""
    try:
        return {i for (i,) in db.session.query(InboxMessage.lead_id)
                .filter(InboxMessage.status == "lead", InboxMessage.lead_id.isnot(None)).all()}
    except Exception:  # skrzynka nie jest wymagana do dashboardu
        db.session.rollback()
        return set()


def _dm_empty():
    by = {k: 0 for k, _ in DM_KINDS}
    return {"in": 0, "in_by": dict(by), "won": 0, "won_by": dict(by), "lost": 0, "won_value": {},
            "cohort_won": 0, "cohort_by": dict(by), "sources": {}, "no_source": []}


def _dm_label(key):
    return f"{DM_MONTH_NAMES[key[1] - 1]} {key[0]}"


def _dm_pct(part, whole):
    return round(100 * part / whole) if whole else None


def month_stats(today=None):
    """{(rok, miesiąc): liczby} od najstarszego miesiąca z danymi (najwyżej DM_MAX_MONTHS) do bieżącego."""
    today = today or to_local(datetime.utcnow()).date()
    inbox_ids = _dm_inbox_lead_ids()
    stats = {}
    for lead in Lead.query.filter(Lead.clickup_pending.isnot(True), own_leads()).order_by(Lead.created_at).all():
        created = to_local(lead.created_at) if lead.created_at else None
        if not created:
            continue
        r = stats.setdefault((created.year, created.month), _dm_empty())
        kind = _dm_kind(lead, inbox_ids)
        r["in"] += 1
        r["in_by"][kind] += 1
        src = (kind, _dm_source_text(lead, kind))
        r["sources"][src] = r["sources"].get(src, 0) + 1
        if kind == "brak" and len(r["no_source"]) < DM_NO_SOURCE_LIST:
            r["no_source"].append(lead)
        if lead.stage in WON_STAGES:
            r["cohort_won"] += 1
            r["cohort_by"][kind] += 1
    first_key = min(stats) if stats else None  # pierwszy miesiąc z leadami = start CRM (bywa tam też zaległość z przenosin)
    for lead, stage, when in closed_lead_events(include_copies=False):
        r = stats.setdefault((when.year, when.month), _dm_empty())
        if stage == "Wygrany":
            r["won"] += 1
            r["won_by"][_dm_kind(lead, inbox_ids)] += 1
            if lead.value_pln:
                cur = lead.currency or M(lead_market(lead))["currency"]
                r["won_value"][cur] = r["won_value"].get(cur, 0) + lead.value_pln
        else:
            r["lost"] += 1
    # ciągła lista miesięcy: od najstarszego z danymi (nie dawniej niż DM_MAX_MONTHS) do bieżącego
    cur = (today.year, today.month)
    keys = [cur]
    while len(keys) < DM_MAX_MONTHS:
        y, m = keys[-1]
        prev = (y, m - 1) if m > 1 else (y - 1, 12)
        if not any(k <= prev for k in stats):
            break
        keys.append(prev)
    out = {}
    for k in reversed(keys):
        r = stats.get(k) or _dm_empty()
        r["mail_total"] = sum(r["in_by"][x] for x in DM_MAIL_KINDS)
        r["mail_won"] = sum(r["won_by"][x] for x in DM_MAIL_KINDS)
        r["mail_cohort"] = sum(r["cohort_by"][x] for x in DM_MAIL_KINDS)
        order = [x for x, _ in DM_KINDS]
        r["source_rows"] = sorted(((kind, text, n) for (kind, text), n in r["sources"].items()),
                                 key=lambda it: (order.index(it[0]), -it[2], it[1].lower()))
        r["first"] = k == first_key
        r["rate"] = _dm_pct(r["won"], r["in"])
        r["cohort_rate"] = _dm_pct(r["cohort_won"], r["in"])
        r["label"] = _dm_label(k)
        r["key"] = f"{k[0]}-{k[1]:02d}"
        r["current"] = k == cur
        out[k] = r
    return out


@app.route("/crm/miesiac")
def crm_month_dashboard():
    """Dashboard miesiąca: ?m=RRRR-MM (domyślnie bieżący), pod spodem archiwum wszystkich miesięcy."""
    stats = month_stats()
    keys = list(stats)  # od najstarszego
    sel = keys[-1]
    raw = request.args.get("m", "")
    if re.fullmatch(r"\d{4}-\d{2}", raw) and (int(raw[:4]), int(raw[5:])) in stats:
        sel = (int(raw[:4]), int(raw[5:]))
    i = keys.index(sel)
    prev = stats[keys[i - 1]] if i > 0 else None
    nxt = stats[keys[i + 1]] if i + 1 < len(keys) else None
    before = [stats[k] for k in keys[max(0, i - DM_AVG_MONTHS):i] if stats[k]["in"]]
    avg_rate = _dm_pct(sum(r["won"] for r in before), sum(r["in"] for r in before)) if before else None
    rows = [stats[k] for k in reversed(keys)]  # archiwum: najnowszy na górze
    audit, audit_when = _dm_audit()
    top = max([r["in"] for r in rows] + [1])
    return render_template("crm/miesiac.html", s=stats[sel], prev=prev, nxt=nxt, avg_rate=avg_rate,
                           avg_months=len(before), rows=rows, top=top, kinds=DM_KINDS, kind_labels=dict(DM_KINDS),
                           mail_kinds=DM_MAIL_KINDS, audit=audit, audit_when=audit_when, audit_labels=DM_AUDIT_LABELS)
