# Część crm.py — wspólna dla CRM PL i CRM LT/DE (ten sam plik w obu repozytoriach; zmiana tutaj = zmiana w obu).
# Wczytywana przez _include("dashboard_miesiac") na końcu crm.py — działa w przestrzeni nazw crm.py.
# Temat: DASHBOARD MIESIĄCA — najprostszy obraz miesiąca dla całego zespołu (pierwsza pozycja w menu)
#
# Na każdy miesiąc (także archiwalne) to samo, bez zbędnych danych:
# - ile leadów wpadło i skąd: ✦ z poczty (formularz / Formspree i zwykły mail), ClickUp (reklamy), inne,
# - ile zamknęliśmy (wygrane i stracone w tym miesiącu — jak w Statystykach: wg obecnego etapu leada i daty zamknięcia),
# - skuteczność: wygrane w miesiącu na leady, które w nim wpadły — czy mało wygranych to mało leadów, czy gorzej zamykamy,
# - ile z leadów tego miesiąca jest już wygranych (według źródła).
# Liczymy tylko leady tego CRM (bez poczekalni ClickUp i bez kopii wygranych z drugiego CRM). Nic nie zapisuje.

DM_MONTH_NAMES = ("Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec", "Lipiec", "Sierpień", "Wrzesień",
                  "Październik", "Listopad", "Grudzień")
DM_MAX_MONTHS = 24  # archiwum: najwyżej tyle ostatnich miesięcy
DM_AVG_MONTHS = 6  # skuteczność porównujemy ze średnią z tylu poprzednich miesięcy
DM_KINDS = (("form", "Formularz (Formspree)"), ("mail", "Zwykły mail"), ("clickup", "ClickUp (reklamy)"),
            ("inne", "Inne (telefon, polecenie…)"))


def _dm_kind(lead):
    """Źródło leada na dashboardzie: form | mail (razem „z poczty”) | clickup | inne."""
    origin = lead_origin(lead)
    if origin == "poczta":
        return "form" if direct_label(lead) == "Formularz" else "mail"
    return origin if origin in ("clickup", "inne") else "inne"


def _dm_empty():
    by = {k: 0 for k, _ in DM_KINDS}
    return {"in": 0, "in_by": dict(by), "won": 0, "won_by": dict(by), "lost": 0, "won_value": {},
            "cohort_won": 0, "cohort_by": dict(by)}


def _dm_label(key):
    return f"{DM_MONTH_NAMES[key[1] - 1]} {key[0]}"


def _dm_pct(part, whole):
    return round(100 * part / whole) if whole else None


def month_stats(today=None):
    """{(rok, miesiąc): liczby} od najstarszego miesiąca z danymi (najwyżej DM_MAX_MONTHS) do bieżącego."""
    today = today or to_local(datetime.utcnow()).date()
    stats = {}
    for lead in Lead.query.filter(Lead.clickup_pending.isnot(True), own_leads()).all():
        created = to_local(lead.created_at) if lead.created_at else None
        if not created:
            continue
        r = stats.setdefault((created.year, created.month), _dm_empty())
        kind = _dm_kind(lead)
        r["in"] += 1
        r["in_by"][kind] += 1
        if lead.stage in WON_STAGES:
            r["cohort_won"] += 1
            r["cohort_by"][kind] += 1
    for lead, stage, when in closed_lead_events(include_copies=False):
        r = stats.setdefault((when.year, when.month), _dm_empty())
        if stage == "Wygrany":
            r["won"] += 1
            r["won_by"][_dm_kind(lead)] += 1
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
        r["mail_total"] = r["in_by"]["form"] + r["in_by"]["mail"]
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
    top = max([r["in"] for r in rows] + [1])
    return render_template("crm/miesiac.html", s=stats[sel], prev=prev, nxt=nxt, avg_rate=avg_rate,
                           avg_months=len(before), rows=rows, top=top, kinds=DM_KINDS)
