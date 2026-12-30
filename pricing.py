"""Kalkulator wyceny wynajmu robota: stawka za czas na miejscu + dojazd (ten sam plik w CRM PL i LT/DE).

Zasady wspólne — stawki każdego rynku są w market.py (zmiana w Railway: CALC_<NAZWA>_<RYNEK>, np. CALC_BASE_8H_DE):
- 8 h na miejscu = cena bazowa rynku, 4 h = 6/8 tej ceny, 2 h = połowa,
- dojazd = stawka za km w jedną stronę × 2 (tam i z powrotem),
- każda godzina po 22:00 (do 6:00 rano) liczy się × 1,5 stawki godzinowej pakietu,
- dojazd (razem z noclegami) nie może być więcej niż 30% ceny — jeśli jest, cena idzie w górę tak, żeby stanowił
  dokładnie 30% (daleki wyjazd zabiera cały dzień ekipy),
- kilka dni z rzędu: od 2 dni −15% od całości,
- cena do oferty: pełne setki (reszta od `round_up_from` w górę → następna setka).

Polska (PLN, z Warszawy albo z Katowic): 8 h = 5 500 zł, 1,50 zł/km; nocleg 300 zł dopiero powyżej 300 km — bliżej
ekipa wraca codziennie (dojazd za każdy dzień), dalej zostaje na miejscu (jeden dojazd + nocleg za każdy dzień);
bez ceny minimalnej; do oferty zawsze w górę do setki.
Litwa i Niemcy (EUR, km od granicy z Polską): nocleg zawsze — jeden za każdy dzień (ekipa zostaje, jeden dojazd);
cena minimalna 1 900 € (CALC_MIN_PRICE_LT / _DE); do oferty pełne setki, od 25 € w górę (CALC_ROUND_UP_FROM).
Dla Litwy działają też stare nazwy zmiennych bez końcówki: CALC_BASE_8H, CALC_KM_RATE, CALC_LODGING.
"""
import math
import os

import market as _market

CURRENCY = {"PLN": "zł", "EUR": "€"}


def _env_num(name, default):
    try:
        return float(os.environ.get(name, "").replace(",", ".")) if os.environ.get(name, "").strip() else default
    except ValueError:
        return default


def _round_up_from(m):
    """Od ilu jednostek reszty cena do oferty idzie do następnej setki (PL: zawsze w górę, LT/DE: od 25 €)."""
    raw = os.environ.get(f"CALC_ROUND_UP_FROM_{m['code'].upper()}", "").strip()
    if raw:
        return int(_env_num(f"CALC_ROUND_UP_FROM_{m['code'].upper()}", 25))
    if m["code"] != "pl" and os.environ.get("CALC_ROUND_UP_FROM", "").strip():
        return int(_env_num("CALC_ROUND_UP_FROM", 25))  # dawna wspólna zmienna serwisu LT/DE
    return int(m.get("price_round_up_from", 25))


def rates(code=None):
    """Cennik rynku: {code, cur, base, km, lodging, lodging_from_km, min, round_up_from, departures}.
    lodging_from_km None = nocleg zawsze; departures {klucz: (etykieta, „z …”, (lat, lon))}."""
    m = _market.get(code or _market.DEFAULT)
    return {
        "code": m["code"],
        "cur": CURRENCY.get(m.get("currency", "EUR"), m.get("currency", "EUR")),
        "base": int(_market.env_num(m["code"], "CALC_BASE_8H", m["price_base"])),
        "km": _market.env_num(m["code"], "CALC_KM_RATE", m["price_km"]),
        "lodging": int(_market.env_num(m["code"], "CALC_LODGING", m["price_lodging"])),
        "lodging_from_km": m.get("price_lodging_from_km"),
        "min": int(_market.env_num(m["code"], "CALC_MIN_PRICE", m.get("price_min", 0))),
        "round_up_from": _round_up_from(m),
        "departures": _departures(m),
    }


def _departures(m):
    """Punkty wyjazdu rynku; dla Litwy współrzędne granicy można zmienić CALC_BORDER_LAT / CALC_BORDER_LON."""
    deps = dict(m["departures"])
    if m["code"] == "lt" and "granica_lt" in deps:
        label, frm, (lat, lon) = deps["granica_lt"]
        deps["granica_lt"] = (label, frm, (_env_num("CALC_BORDER_LAT", lat), _env_num("CALC_BORDER_LON", lon)))
    return deps


# cennik rynku domyślnego tego serwisu (CRM PL: Polska, CRM LT/DE: Litwa) — stałe dla starszego kodu i szablonów
_DEFAULT = rates()
BASE_8H = _DEFAULT["base"]
HOUR_FACTORS = {8: 8 / 8, 4: 6 / 8, 2: 4 / 8}
KM_RATE = _DEFAULT["km"]
TRIPS = 2
TRAVEL_MAX_SHARE = 0.30
# cena do oferty: zawsze pełne setki na każdym rynku; od ilu reszty w górę — round_up_from rynku
# (PL: zawsze, LT/DE: od 25 €). Dawna zmienna CALC_ROUND_TO (50) nie zmieniała żadnej ceny — już jej nie czytamy.
ROUND_TO = 100
NIGHT_FROM, NIGHT_TO = 22, 6   # godziny nocne: od 22:00 do 6:00
NIGHT_MULT = 1.5               # godzina nocna = 1,5 × stawka godzinowa pakietu
LODGING_KM = _DEFAULT["lodging_from_km"] or 0  # 0 = nocleg zawsze
LODGING_COST = _DEFAULT["lodging"]
DAY_DISCOUNTS = {2: 0.15}  # rabat od całości od 2 dni; więcej dni = tak samo (jak na 33bots.pl)
MAX_DAYS = 7

DEPARTURES = {k: v[0] for k, v in _DEFAULT["departures"].items()}
DEPARTURES_FROM = {k: v[1] for k, v in _DEFAULT["departures"].items()}


def parse_start(text):
    """'20:30' / '20' / '20.30' -> godzina jako liczba (20.5) albo None."""
    t = str(text or "").strip().replace(".", ":").replace(",", ":")
    if not t:
        return None
    hh, _, mm = t.partition(":")
    try:
        h, m = int(hh), int(mm or 0)
    except ValueError:
        return None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return h + m / 60


def night_hours(start, hours):
    """Ile z `hours` godzin od godziny `start` (np. 20.5) wypada w nocy (22:00–6:00)."""
    if start is None:
        return 0.0
    end = start + hours
    total = 0.0
    # okna nocne: poprzednia noc (do 6:00), ta noc (22:00–6:00 następnego dnia)
    for a, b in ((NIGHT_FROM - 24, NIGHT_TO), (NIGHT_FROM, NIGHT_TO + 24)):
        total += max(0.0, min(end, b) - max(start, a))
    return round(total, 2)


def fmt_hour(value):
    value %= 24
    return f"{int(value):02d}:{int(round((value - int(value)) * 60)):02d}"


def day_discount(days):
    return DAY_DISCOUNTS.get(min(days, max(DAY_DISCOUNTS)), 0.0) if days > 1 else 0.0


def quote(hours, km_one_way, night=0.0, days=1, r=None):
    """Wycena dla liczby godzin dziennie (2/4/8), odległości w jedną stronę (km), godzin po 22:00
    dziennie (`night`, np. z night_hours()) i liczby dni; `r` = rates(rynek), domyślnie rynek tego serwisu.
    Zwraca dict z rozbiciem (base, night_extra — za jeden dzień; onsite, travel, lodging — za całość)."""
    if hours not in HOUR_FACTORS:
        raise ValueError(f"czas: {', '.join(str(h) for h in sorted(HOUR_FACTORS))} h")
    days = max(1, min(int(days or 1), MAX_DAYS))
    km = int(round(max(0.0, float(km_one_way or 0))))
    night = min(max(0.0, float(night or 0)), float(hours))
    r = r or _DEFAULT
    base = round(r["base"] * HOUR_FACTORS[hours])
    hourly = base / hours
    night_extra = round(night * hourly * (NIGHT_MULT - 1))
    onsite = (base + night_extra) * days
    lodging_from = r.get("lodging_from_km")
    stays = lodging_from is None or km > lodging_from  # daleko (albo zawsze): ekipa zostaje; blisko: wraca codziennie
    round_trips = 1 if stays else days
    travel = round(km * r["km"] * TRIPS) * round_trips
    nights = days if stays else 0
    lodging = r["lodging"] * nights
    trip = travel + lodging  # koszty wyjazdu — to one podlegają limitowi 30%
    subtotal = onsite + trip
    raise_by = 0
    if trip > TRAVEL_MAX_SHARE * subtotal:
        lifted = math.ceil(trip / TRAVEL_MAX_SHARE)
        raise_by, subtotal = lifted - subtotal, lifted
    pct = day_discount(days)
    discount = round(subtotal * pct)
    total = subtotal - discount
    minimum = int(r.get("min") or 0)
    min_raise = minimum - total if total < minimum else 0  # cena minimalna rynku (Litwa i Niemcy: 1 900 €)
    total += min_raise
    return {
        "hours": hours, "days": days, "km": km, "base": base, "hourly": hourly, "night": night,
        "night_extra": night_extra, "onsite": onsite, "round_trips": round_trips, "travel": travel,
        "nights": nights, "lodging": lodging, "raise_by": raise_by, "subtotal": subtotal,
        "discount_pct": pct, "discount": discount, "total": total,
        "travel_share": trip / subtotal if subtotal else 0.0,
        "rounded": round_price(total, r.get("round_up_from")), "rate": r["km"], "lodging_cost": r["lodging"],
        "lodging_km": lodging_from, "base8": r["base"], "min": minimum, "min_raise": min_raise,
        "cur": r.get("cur") or _DEFAULT["cur"],
    }


ROUND_UP_FROM = _DEFAULT["round_up_from"]


def round_price(total, up_from=None):
    """Cena do oferty: pełne setki. LT/DE (od 25 € w górę): 2024 → 2000, 2125 → 2200; PL (zawsze w górę): 4125 → 4200."""
    up_from = ROUND_UP_FROM if up_from is None else up_from
    base = int(total // ROUND_TO) * ROUND_TO
    return base + ROUND_TO if total - base >= up_from else base


def fmt_num(value):
    return f"{value:g}".replace(".", ",")


def fmt_zl(value, cur=None):
    """Kwota w walucie rynku: „5 500 zł” w CRM PL, „2 100 €” w CRM LT/DE (nazwa z czasów samego CRM PL)."""
    return f"{int(round(value)):,}".replace(",", " ") + " " + (cur or _DEFAULT["cur"])


def days_label(n):
    return "1 dzień" if n == 1 else f"{n} dni"


def describe(q, departure_label="", place=""):
    """Rozbicie wyceny jednym tekstem (do notatki w leadzie i dla asystenta)."""
    cur = q.get("cur") or _DEFAULT["cur"]
    money = lambda v: fmt_zl(v, cur)  # noqa: E731
    route = f"{departure_label} → {place}, " if departure_label and place else ""
    rate = f"{q.get('rate', KM_RATE):.2f}".replace(".", ",")
    days = q.get("days", 1)
    per_day = " / dzień" if days > 1 else ""
    lines = [f"Wycena: {q['hours']} h na miejscu = {money(q['base'])}{per_day}"]
    if q.get("night_extra"):
        lines.append(f"Dopłata nocna: {fmt_num(q['night'])} h po {NIGHT_FROM}:00 (× {fmt_num(NIGHT_MULT)}) "
                     f"= +{money(q['night_extra'])}{per_day}")
    if days > 1:
        lines.append(f"Na miejscu razem: {days_label(days)} = {money(q['onsite'])}")
    one_trip = q["travel"] // max(1, q.get("round_trips", 1))
    trips = f" × {q['round_trips']} (codzienny powrót)" if q.get("round_trips", 1) > 1 else ""
    lines.append(f"Dojazd: {route}≈{q['km']} km × 2 × {rate} {cur} = {money(one_trip)}{trips}"
                 + (f" = {money(q['travel'])}" if trips else ""))
    if q.get("lodging"):
        nights = q.get("nights", 1)
        label = f"Nocleg (powyżej {q['lodging_km']} km)" if q.get("lodging_km") else "Nocleg"
        lines.append(f"{label}: {nights} × {money(q.get('lodging_cost', LODGING_COST))} = +{money(q['lodging'])}"
                     if nights > 1 else f"{label}: +{money(q['lodging'])}")
    if q["raise_by"]:
        lines.append(f"Dojazd{' z noclegiem' if q.get('lodging') else ''} > {int(TRAVEL_MAX_SHARE * 100)}% ceny "
                     f"→ cena podniesiona o {money(q['raise_by'])}")
    if q.get("discount"):
        lines.append(f"Rabat za {days_label(days)} (−{q['discount_pct'] * 100:.0f}% od całości "
                     f"{money(q['subtotal'])}): −{money(q['discount'])}")
    if q.get("min_raise"):
        lines.append(f"Cena minimalna {money(q['min'])} → +{money(q['min_raise'])}")
    lines.append(f"Razem: {money(q['total'])} netto (dojazd{' z noclegiem' if q.get('lodging') else ''} "
                 f"{q['travel_share'] * 100:.0f}% ceny przed rabatem), " if q.get("discount") else
                 f"Razem: {money(q['total'])} netto (dojazd{' z noclegiem' if q.get('lodging') else ''} "
                 f"{q['travel_share'] * 100:.0f}% ceny), ")
    lines[-1] += f"do oferty: {money(q['rounded'])}"
    return "\n".join(lines)
