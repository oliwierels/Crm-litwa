# Część crm.py — wspólna dla CRM PL i CRM LT/DE (ten sam plik w obu repozytoriach; zmiana tutaj = zmiana w obu).
# Wczytywana przez _include("listy_kontaktow") na końcu crm.py — działa w przestrzeni nazw crm.py.
# Temat: LISTY Z EXCELA — piszemy do ludzi z pliku (np. firmy z targów) prosto z CRM, zamiast z Claude'a i Excela
#
# 1. Wgrywasz Excel (.xlsx) albo CSV. CRM sam znajduje kolumny z e-mailem, osobą, firmą i telefonem, a cały wiersz
#    zachowuje (Claude z niego korzysta). Od razu pomija adresy, które są już leadami, dostały mail z innej listy,
#    są automatami (no-reply), powtarzają się w pliku albo mają w pliku status „Nie kontaktować” — z powodem.
#    Firmy bez adresu zostają na liście („bez e-maila”) — adres i zgodę dopisuje się w CRM.
#    Niemcy (LIST_CONSENT_MARKETS, domyślnie „de”): mail tylko do osoby z wpisaną zgodą (kiedy, kto) — w pliku
#    kolumna „Zgoda na mail” albo pole przy osobie w CRM. Bez zgody nic nie wychodzi, kolejka ją pomija.
# 2. Claude pisze KAŻDEMU osobny mail w języku rynku listy (Niemcy: po niemiecku, forma „Sie”), według instrukcji
#    zespołu i danych z wiersza. Nic nie wymyśla ponad dane.
# 3. Ty sprawdzasz, poprawiasz i zatwierdzasz. Nic nie wychodzi samo: albo „Wyślij” przy osobie, albo kolejka po
#    Twoim starcie — powoli (domyślnie 5 na godzinę, 9–17, pon–pt, najwyżej 40 dziennie z listy i LIST_DAILY_MAX
#    ze wszystkich list), tylko zatwierdzone, każdy adres najwyżej raz. Na końcu każdego maila jest zdanie
#    o wypisaniu się („NEIN”) i nagłówek List-Unsubscribe — dla dostarczalności domeny.
# 4. Odpowiedź (mail od tej osoby po wysyłce, zsynchronizowany w Poczcie) → status „odpisał(a)” + dzwonek; jednym
#    kliknięciem robisz z niej leada (z historią: co wysłaliśmy i co odpisała).
# Nowe tabele: contact_lists, contact_list_items (db.create_all) — opis i cofnięcie w docs/MIGRACJE.md.

import csv as _lc_csv
import io as _lc_io

LC_MAX_ROWS = 3000  # tyle wierszy z jednego pliku
LC_MAX_FILE = 8 * 1024 * 1024  # 8 MB
LC_MAX_RATE = 20  # najwięcej maili na godzinę z jednej listy (jak Blitzkrieg)
LC_DAILY_MAX = int(os.environ.get("LIST_DAILY_MAX", "60") or 60)  # najwięcej maili dziennie ze wszystkich list (domena!)
LC_AI_MODEL = os.environ.get("LIST_AI_MODEL", "").strip() or OFFER_AI_MODEL
LC_STATUSES = {"nowy": "mail do napisania", "szkic": "do sprawdzenia", "gotowy": "zatwierdzony", "wyslany": "wysłany",
               "odpisal": "odpisał(a)", "blad": "błąd wysyłki", "pominiety": "pominięty", "wysylanie": "wysyłanie…"}
LC_SENDABLE = ("szkic", "gotowy")  # przycisk „Wyślij” (kolejka bierze tylko „gotowy”)
LC_STALE_MIN = 15  # „wysyłanie…” dłużej niż tyle minut = wysyłka przerwana (restart) — sprawdzamy Wysłane
_LC_LOCK = threading.Lock()
_LC_DRAFTING = {}  # id listy → {"done", "total", "error"} — Claude pisze w tle

# nagłówki kolumn (po polsku, niemiecku, litewsku i angielsku) — porównujemy bez wielkości liter i znaków
_LC_HEADS = {
    "email": ("e-mail", "email", "mail", "e-mail-adresse", "emailadresse", "adres e-mail", "adres email",
              "el. paštas", "el paštas", "el.paštas", "e-mail adresse"),
    "name": ("imię i nazwisko", "imie i nazwisko", "osoba kontaktowa", "osoba", "kontakt", "ansprechpartner",
             "ansprechperson", "kontaktperson", "name", "full name", "contact", "contact person", "vardas pavardė",
             "kontaktinis asmuo"),
    "first": ("imię", "imie", "vorname", "first name", "firstname", "vardas"),
    "last": ("nazwisko", "nachname", "last name", "lastname", "surname", "pavardė"),
    "company": ("firma", "company", "unternehmen", "firmenname", "organisation", "organization", "nazwa firmy",
                "aussteller", "wystawca", "įmonė", "imone", "company name"),
    "phone": ("telefon", "tel", "tel.", "phone", "telefonnummer", "handy", "mobil", "mobile", "telefono numeris"),
    "city": ("miasto", "stadt", "city", "ort", "miestas"),
    "consent": ("zgoda", "zgoda na mail", "einwilligung", "consent", "opt-in", "optin", "sutikimas"),
    "status": ("status", "stan"),
}
_LC_DO_NOT_CONTACT = re.compile(r"(?i)nie kontaktowa|nie zainteresowan|nicht kontaktieren|kein interesse|abgelehnt|"
                                r"do not contact|unsubscribed|wypisan")


class ContactList(db.Model):
    """Lista ludzi z pliku, do których piszemy z CRM (jeden plik = jedna lista)."""
    __tablename__ = "contact_lists"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    market = db.Column(db.String(2), nullable=False, default=_default_market)  # język maili i skrzynka nadawcy
    sender_id = db.Column(db.Integer, nullable=False)
    instruction = db.Column(db.Text)  # o czym i do kogo piszemy — dla Claude'a
    columns = db.Column(db.Text)  # JSON: kolumny z pliku
    filename = db.Column(db.String(200))
    status = db.Column(db.String(20), nullable=False, default="szkic")  # kolejka: szkic | trwa | pauza | koniec
    rate_per_hour = db.Column(db.Integer, nullable=False, default=5)
    hour_from = db.Column(db.Integer, default=9)  # czas warszawski (= niemiecki)
    hour_to = db.Column(db.Integer, default=17)
    daily_max = db.Column(db.Integer, default=40)
    created_by = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    started_at = db.Column(db.DateTime)
    last_sent_at = db.Column(db.DateTime)

    contacts = db.relationship("ListContact", backref="clist", cascade="all, delete-orphan", order_by="ListContact.id")


class ListContact(db.Model):
    """Jedna osoba z listy: dane z pliku, mail napisany przez Claude'a i co się z nim stało."""
    __tablename__ = "contact_list_items"
    id = db.Column(db.Integer, primary_key=True)
    list_id = db.Column(db.Integer, db.ForeignKey("contact_lists.id"), nullable=False, index=True)
    email = db.Column(db.String(200), nullable=False, default="", index=True)
    name = db.Column(db.String(200))
    company = db.Column(db.String(200))
    phone = db.Column(db.String(60))
    city = db.Column(db.String(120))
    consent = db.Column(db.String(200))  # zgoda na mail: kiedy i kto (Niemcy: bez niej nic nie wychodzi)
    data = db.Column(db.Text)  # JSON: cały wiersz z pliku {kolumna: wartość}
    status = db.Column(db.String(20), nullable=False, default="nowy")  # LC_STATUSES
    subject = db.Column(db.String(300))
    body = db.Column(db.Text)
    note = db.Column(db.String(300))  # powód pominięcia, błąd, uwaga Claude'a
    drafted_at = db.Column(db.DateTime)
    approved_at = db.Column(db.DateTime)
    sent_at = db.Column(db.DateTime)
    message_id = db.Column(db.String(400))
    replied_at = db.Column(db.DateTime)
    reply_snippet = db.Column(db.String(600))
    lead_id = db.Column(db.Integer)

    def row(self):
        try:
            return json.loads(self.data or "{}")
        except ValueError:
            return {}


def _lc_ensure_columns():
    """Kolumny dodane po pierwszym wdrożeniu tabel (docs/MIGRACJE.md) — tylko ADD COLUMN, nic nie usuwa."""
    insp = db.inspect(db.engine)
    if "contact_list_items" not in insp.get_table_names():
        return  # nowa baza — db.create_all() założy tabelę od razu ze wszystkimi kolumnami
    cols = {c["name"] for c in insp.get_columns("contact_list_items")}
    with db.engine.begin() as conn:
        if "consent" not in cols:
            conn.exec_driver_sql("ALTER TABLE contact_list_items ADD COLUMN consent VARCHAR(200)")


with app.app_context():
    try:
        _lc_ensure_columns()
    except Exception:  # baza chwilowo niedostępna — db.create_all niżej i tak zgłosi problem
        app.logger.exception("listy_kontaktow: kolumny")


def lc_needs_consent(cl):
    """Na tym rynku mail z listy wychodzi tylko po zgodzie (Niemcy: § 7 UWG — zasady zespołu)."""
    codes = {c.strip().lower() for c in os.environ.get("LIST_CONSENT_MARKETS", "de").split(",") if c.strip()}
    return (cl.market or "").lower() in codes


def lc_consent_problem(cl, ct):
    if lc_needs_consent(cl) and not (ct.consent or "").strip():
        return ("brak zgody na mail — w Niemczech piszemy dopiero po zgodzie (np. z rozmowy). Wpisz przy osobie, "
                "kiedy i kto ją dał.")
    return None


# ---------- wczytanie pliku ----------

_LC_EMAIL_IN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def _lc_email_in(text):
    """Adres e-mail z komórki (także „Anna <anna@firma.de>” albo „Kontakt: anna@firma.de”) albo ''."""
    m = _LC_EMAIL_IN.search(text or "")
    return m.group(0).lower() if m else ""


def _lc_norm(text):
    return re.sub(r"\s+", " ", re.sub(r"[_*:()\[\]]", " ", str(text or "").strip().lower())).strip()


def _lc_cell(v):
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d") if not (v.hour or v.minute) else v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return re.sub(r"\s+", " ", str(v)).strip()[:500]


def _lc_read_rows(filename, data):
    """Wiersze pliku (lista list tekstów). Excel: pierwszy arkusz; CSV: ; , albo tabulator, UTF-8 / Windows-1250."""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")) or data[:2] == b"PK":
        import openpyxl
        wb = openpyxl.load_workbook(_lc_io.BytesIO(data), read_only=True, data_only=True)
        try:
            ws = wb.worksheets[0]
            rows = []
            for r in ws.iter_rows(values_only=True):
                rows.append([_lc_cell(v) for v in r])
                if len(rows) > LC_MAX_ROWS + 20:
                    break
            return rows
        finally:
            wb.close()
    if name.endswith(".xls"):
        raise ValueError("stary format .xls — zapisz plik w Excelu jako .xlsx albo CSV")
    for enc in ("utf-8-sig", "cp1250", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:5000]
    delim = max((";", ",", "\t"), key=sample.count)
    return [[_lc_cell(v) for v in r] for r in _lc_csv.reader(_lc_io.StringIO(text), delimiter=delim)][:LC_MAX_ROWS + 20]


def _lc_find_columns(header, rows):
    """{rola: numer kolumny} po nagłówkach; e-mail także po zawartości (kolumna, w której są adresy)."""
    heads = [_lc_norm(h) for h in header]
    found = {}
    for role in ("email", "company", "first", "last", "name", "phone", "city", "consent", "status"):
        for i, h in enumerate(heads):
            if i in found.values() or not h:
                continue
            if h in _LC_HEADS[role] or any(h.startswith(x + " ") for x in _LC_HEADS[role] if len(x) > 3):
                found[role] = i
                break
    if "email" not in found:
        best, best_n = None, 0
        for i in range(len(header)):
            n = sum(1 for r in rows[:200] if i < len(r) and _lc_email_in(r[i]))
            if n > best_n:
                best, best_n = i, n
        if best is not None and best_n:
            found["email"] = best
    return found


def _lc_parse(filename, data):
    """(kolumny, [wiersz-dict]) — nagłówek to pierwszy wiersz z co najmniej dwiema wartościami."""
    rows = [r for r in _lc_read_rows(filename, data) if any(c for c in r)]
    if not rows:
        raise ValueError("plik jest pusty")
    start = next((i for i, r in enumerate(rows) if sum(1 for c in r if c) >= 2), 0)
    header = [h or f"kolumna {i + 1}" for i, h in enumerate(rows[start])]
    body = rows[start + 1:start + 1 + LC_MAX_ROWS]
    cols = _lc_find_columns(header, body)
    out = []
    for r in body:
        rec = {header[i]: r[i] for i in range(min(len(header), len(r))) if r[i]}
        get = lambda role: (r[cols[role]] if role in cols and cols[role] < len(r) else "")  # noqa: E731
        email = _lc_email_in(get("email"))
        if not email:  # adres w innej kolumnie wiersza
            email = next((e for e in (_lc_email_in(c) for c in r) if e), "")
        name = get("name") or " ".join(x for x in (get("first"), get("last")) if x)
        out.append({"email": email[:200], "name": name[:200], "company": (get("company") or "")[:200],
                    "phone": (get("phone") or "")[:60], "city": (get("city") or "")[:120],
                    "consent": (get("consent") or "")[:200], "status": get("status") or "", "row": rec})
    return header, out


def _lc_lead_by_email(email):
    if not email:
        return None
    e = email.lower()
    return all_markets(Lead.query).filter(db.or_(db.func.lower(Lead.contact_email) == e,
                                                 db.func.lower(Lead.contact_email2) == e)).first()


def _lc_already_written(email, exclude_id=None):
    q = ListContact.query.filter(db.func.lower(ListContact.email) == (email or "").lower(),
                                 ListContact.status.in_(("wyslany", "odpisal")))
    if exclude_id:
        q = q.filter(ListContact.id != exclude_id)
    return q.first()


def lc_skip_reason(email, exclude_id=None):
    """Dlaczego nie piszemy do tego adresu (albo None)."""
    if not EMAIL_RE.match(email or ""):
        return "brak poprawnego adresu e-mail"
    if is_machine_address(email):
        return "adres automatu (no-reply) — nikt tego nie przeczyta"
    lead = _lc_lead_by_email(email)
    if lead:
        return f"już jest leadem #{lead.id} ({lead.company})"
    done = _lc_already_written(email, exclude_id)
    if done:
        return f"dostał(a) już mail z listy „{done.clist.name}”"
    return None


def _lc_company_key(text):
    """Nazwa firmy do porównań: bez wielkości liter, znaków i formy prawnej („Alpha GmbH” = „alpha”)."""
    t = _LC_LEGAL_TAIL.sub("", str(text or "").lower())
    return re.sub(r"[^0-9a-ząćęłńóśźżäöüßėįųūšž]+", " ", t).strip()


_LC_LEGAL_TAIL = re.compile(r"(?i)[\s,]+(gmbh\s*&\s*co\.?\s*kg|gmbh|ag|kg|ug|e\.?\s*k\.?|mbh|sp\.?\s*z\s*o\.?\s*o\.?|s\.?\s*a\.?|uab)\b.*$")
_LC_FIELDS = ("email", "name", "company", "phone", "city")


_LC_STATUS_NOTE = ("status „", "w pliku: „")  # notatka pominięcia przez status (nowa i starsza)


def _lc_status_skip(status):
    return f"status „{status[:80]}” — nie kontaktujemy" if status and _LC_DO_NOT_CONTACT.search(status) else None


def upsert_list_contacts(cl, rows, header=None):
    """Dokłada wiersze do listy, której przybywa: ta sama osoba (e-mail, a bez e-maila ta sama firma) jest
    aktualizowana, nowa — dopisana. Niczego nie usuwa i niczego nie wysyła; stan z CRM (szkic, wysyłka, zgoda
    wpisana w CRM) zostaje. Nowe kolumny pliku dochodzą do listy. Zwraca liczby."""
    counts = {"dodane": 0, "zaktualizowane": 0, "bez_zmian": 0, "pominiete": 0, "powtorki": 0}
    cols = json.loads(cl.columns or "[]")
    for h in header or []:
        if h and h not in cols:
            cols.append(h)
    cl.columns = json.dumps(cols, ensure_ascii=False)
    by_email, by_company = {}, {}
    for c in cl.contacts:
        if c.email:
            by_email[c.email.lower()] = c
        if _lc_company_key(c.company):
            by_company.setdefault(_lc_company_key(c.company), c)
    touched = set()
    for r in rows:
        email = (r.get("email") or "").lower()
        ckey = _lc_company_key(r.get("company"))
        ct = by_email.get(email) if email else None
        if ct is None and ckey and ckey in by_company:
            cand = by_company[ckey]
            if not email or not cand.email:  # bez e-maila (po którejś stronie) — ta sama firma to ta sama pozycja
                ct = cand
        if ct is not None and ct.id in touched and email and ct.email == email:
            counts["powtorki"] += 1
            continue
        if ct is None:
            reason = _lc_status_skip(r.get("status")) or (lc_skip_reason(email) if email else None)
            ct = ListContact(list_id=cl.id, email=email, name=(r.get("name") or "")[:200], company=(r.get("company") or "")[:200],
                             phone=(r.get("phone") or "")[:60], city=(r.get("city") or "")[:120],
                             consent=(r.get("consent") or "")[:200] or None,
                             data=json.dumps(r.get("row") or {}, ensure_ascii=False),
                             status="pominiety" if reason else "nowy",
                             note=reason or (None if email else "bez e-maila — dopisz adres, gdy go zdobędziesz"))
            cl.contacts.append(ct)
            db.session.flush()
            counts["pominiete" if reason else "dodane"] += 1
        else:
            before = (ct.email, ct.name, ct.company, ct.phone, ct.city, ct.consent, ct.data, ct.status)
            for f in ("name", "company", "phone", "city"):
                val = (r.get(f) or "").strip()
                if val:
                    setattr(ct, f, val[:{"name": 200, "company": 200, "phone": 60, "city": 120}[f]])
            if email and not ct.email:
                reason = lc_skip_reason(email, exclude_id=ct.id)
                ct.email = email
                if reason and ct.status in ("nowy", "szkic", "gotowy", "blad"):
                    ct.status, ct.note = "pominiety", reason
                elif ct.note and ct.note.startswith("bez e-maila"):
                    ct.note = None
            if (r.get("consent") or "").strip() and not (ct.consent or "").strip():
                ct.consent = r["consent"].strip()[:200]  # zgody wpisanej w CRM plik nie nadpisuje
            row = ct.row()
            row.update({k: v for k, v in (r.get("row") or {}).items() if v not in (None, "")})
            ct.data = json.dumps(row, ensure_ascii=False)
            skip = _lc_status_skip(r.get("status"))
            if skip and ct.status in ("nowy", "szkic", "gotowy", "blad"):
                ct.status, ct.note = "pominiety", skip
            after = (ct.email, ct.name, ct.company, ct.phone, ct.city, ct.consent, ct.data, ct.status)
            counts["zaktualizowane" if after != before else "bez_zmian"] += 1
        touched.add(ct.id)
        if ct.email:
            by_email[ct.email.lower()] = ct
        if _lc_company_key(ct.company):
            by_company.setdefault(_lc_company_key(ct.company), ct)
    return counts


def _lc_read_upload(filename, data):
    if not data:
        raise ValueError("wybierz plik Excel (.xlsx) albo CSV")
    if len(data) > LC_MAX_FILE:
        raise ValueError("plik jest za duży (najwyżej 8 MB)")
    header, rows = _lc_parse(filename, data)
    if not rows:
        raise ValueError("w pliku nie ma wierszy pod nagłówkiem")
    return header, rows


def create_contact_list(name, filename, data, instruction, sender_id, user_id, market=None):
    """Nowa lista z pliku. Zwraca (lista, liczby) albo rzuca ValueError z opisem po polsku."""
    header, rows = _lc_read_upload(filename, data)
    cl = ContactList(name=(name or filename or "Lista").strip()[:200], market=market or current_market(),
                     sender_id=sender_id, instruction=(instruction or "").strip()[:4000],
                     columns=json.dumps(header, ensure_ascii=False), filename=(filename or "")[:200], created_by=user_id)
    db.session.add(cl)
    db.session.flush()
    counts = upsert_list_contacts(cl, rows, header)
    db.session.commit()
    return cl, counts


def merge_contact_list_file(cl, filename, data):
    """Kolejna wersja pliku do istniejącej listy (lista rośnie): nowe osoby dochodzą, znane są aktualizowane."""
    header, rows = _lc_read_upload(filename, data)
    counts = upsert_list_contacts(cl, rows, header)
    cl.filename = (filename or cl.filename or "")[:200]
    db.session.commit()
    return counts


LC_FIELD_MAX = 5000  # długość jednej wartości (np. długie „Notatki”) — nie przycinamy po cichu krótkich komórek


def lc_fields_text(row):
    """Wiersz do pola edycji: „Kolumna: wartość”, a dalsze linie wartości wcięte dwiema spacjami — tak, żeby po
    zapisaniu wróciły do tej samej kolumny (także gdy jest w nich dwukropek albo pusta linia)."""
    out = []
    for k, v in (row or {}).items():
        if v in (None, ""):
            continue
        first, *rest = str(v).replace("\r\n", "\n").replace("\r", "\n").split("\n")
        out.append(f"{k}: {first}")
        out.extend("  " + x for x in rest)
    return "\n".join(out)


def parse_fields_text(text):
    """„Kolumna: wartość” — jedna na linię (pola własne osoby w CRM). Linia wcięta albo bez dwukropka to dalszy ciąg
    poprzedniej wartości (komórka z kilkoma liniami), więc nic z niej nie ginie."""
    out, key = {}, None
    for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        indented = line[:1] in (" ", "\t")
        if key is not None and (indented or ":" not in line):
            out[key] = (out[key] + "\n" + (line[2:] if line.startswith("  ") else line.strip()))[:LC_FIELD_MAX]
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            if k.strip():
                key = k.strip()[:200]
                out[key] = v.strip()[:LC_FIELD_MAX]
    return {k: v.strip() for k, v in out.items()}


app.jinja_env.globals["lc_fields_text"] = lc_fields_text


def contact_lists_badge():
    """Licznik w menu: osoby z list tego rynku, które odpisały, a nie mają jeszcze leada."""
    try:
        q = (db.session.query(db.func.count(ListContact.id)).join(ContactList, ContactList.id == ListContact.list_id)
             .filter(ListContact.status == "odpisal", ListContact.lead_id.is_(None)))
        if len(markets.MARKETS) > 1:
            q = q.filter(ContactList.market == current_market())
        return q.scalar() or 0
    except Exception:  # licznik w menu nigdy nie może zepsuć strony
        db.session.rollback()
        return 0


app.jinja_env.globals["contact_lists_badge"] = contact_lists_badge


def contact_row_from_fields(fields):
    """Wiersz z pól (np. od Claude'a z konektora albo z ręcznego dodania) — tak samo jak wiersz z pliku."""
    header = list(fields)
    cols = _lc_find_columns(header, [[fields[h] for h in header]])
    get = lambda role: (str(fields[header[cols[role]]]) if role in cols else "")  # noqa: E731
    email = _lc_email_in(get("email")) or next((e for e in (_lc_email_in(str(v)) for v in fields.values()) if e), "")
    name = get("name") or " ".join(x for x in (get("first"), get("last")) if x)
    return {"email": email, "name": name, "company": get("company"), "phone": get("phone"), "city": get("city"),
            "consent": get("consent"), "status": get("status"), "row": {k: str(v) for k, v in fields.items() if v not in (None, "")}}


# ---------- Claude pisze ----------

LC_AI_TOOL = {
    "name": "zapisz_mail",
    "description": "Zapisuje gotowy mail do tej jednej osoby.",
    "input_schema": {
        "type": "object",
        "properties": {
            "subject": {"type": "string", "description": "krótki, naturalny temat"},
            "body": {"type": "string", "description": "cała treść z powitaniem i podpisem"},
            "uwagi": {"type": "string", "description": "po polsku, opcjonalnie: czego brakowało w danych / co sprawdzić"},
        },
        "required": ["subject", "body"],
    },
}


def _lc_sender(cl):
    return market_sender(USERS_BY_ID.get(cl.sender_id) or USERS[0], cl.market)


def lc_sender_problem(cl):
    """Maile z listy wychodzą tylko ze skrzynki w domenie rynku listy (DE: @33bots.de) — inaczej nic nie wysyłamy."""
    sender = _lc_sender(cl)
    dom = M(cl.market)["domain"]
    email = (sender.get("email") or "").lower()
    if not email.endswith("@" + dom):
        return (f"Brak skrzynki w domenie {dom} dla tej listy (nadawca wyszedłby z {email or 'nieznanego adresu'}) — "
                f"ustaw hasło skrzynki {dom} w Railway; do tego czasu CRM nic nie wysyła.")
    return None


def _lc_system(cl):
    sender = _lc_sender(cl)
    code = cl.market
    sig = " / ".join(x for x in (M(code)["bye"], sender.get("full_name") or sender.get("name"), "33Bots",
                                 sender.get("email"), mail_phone(sender.get("phone"), code)) if x)
    return (
        M(code).get("ai_campaign", "PISZESZ PO POLSKU (forma Pan / Pani). Zacznij od 'Dzień dobry,', zakończ "
                                   "'Pozdrawiam,' + podpis.") + " Poniższe zasady stosuj, ale cały mail ma być w tym języku.\n"
        "Piszesz PIERWSZY mail firmy 33bots (wynajem i sprzedaż robotów humanoidalnych Unitree G1 na targi, "
        "konferencje, eventy firmowe i otwarcia) do jednej osoby, która nas jeszcze nie zna. Dostajesz instrukcję "
        "zespołu (do kogo i o czym piszemy) oraz dane tej osoby z pliku. Mail krótki (60–140 słów), konkretny "
        "i osobisty: nawiąż do tego, co wiadomo o tej firmie lub osobie z danych (np. targi, branża, stanowisko, "
        "miasto), ale nie wymyślaj faktów, których nie ma w danych ani w instrukcji. Jedno jasne pytanie na końcu "
        "(np. czy to dla nich ciekawe albo krótka rozmowa). Bez nachalnej sprzedaży; cen, linków i załączników "
        "tylko jeśli są w instrukcji. Powitanie: gdy znasz nazwisko i płeć osoby — formalne z nazwiskiem "
        "w języku maila (po niemiecku np. 'Sehr geehrte Frau X,' / 'Sehr geehrter Herr X,'), w przeciwnym razie "
        f"neutralne powitanie z zasad języka. Zakończ podpisem: {sig}. Nie dopisuj zdania o wypisaniu się — CRM "
        "dodaje je sam. Nigdy nie pisz 'Edward Warchocki' — tylko 'Unitree G1'. Temat krótki, bez wykrzykników.\n"
        + HUMAN_TYPO_RULE)


def _lc_prompt(cl, ct, feedback=None):
    row = ct.row()
    lines = [f"{k}: {v}" for k, v in row.items() if v]
    if (ct.consent or "").strip():
        lines.append(f"Zgoda na mail (z rozmowy — nawiąż do niej): {ct.consent}")
    text = (f"INSTRUKCJA ZESPOŁU:\n{cl.instruction or '(brak — napisz krótką propozycję robota na ich wydarzenie)'}\n\n"
            "DANE OSOBY Z PLIKU:\n" + ("\n".join(lines) or f"e-mail: {ct.email}"))
    if feedback:
        text += (f"\n\nPOPRZEDNIA WERSJA:\nTemat: {ct.subject or ''}\n{ct.body or ''}\n\n"
                 f"POPRAW WEDŁUG UWAGI: {feedback}")
    return text


def draft_contact(cl, ct, feedback=None):
    """Claude pisze (albo poprawia) mail do jednej osoby — zapisuje jako szkic do sprawdzenia."""
    res = _ai_forced_tool(LC_AI_MODEL, _lc_system(cl), _lc_prompt(cl, ct, feedback), LC_AI_TOOL, max_tokens=1500)
    subject, body = human_text(str(res.get("subject") or "").strip()), human_text(str(res.get("body") or "").strip())
    if not subject or not body:
        raise RuntimeError("Claude nie zwrócił tematu albo treści")
    ct.subject, ct.body = subject[:300], body
    ct.status, ct.drafted_at, ct.approved_at = "szkic", datetime.utcnow(), None
    ct.note = (str(res.get("uwagi") or "").strip()[:300]) or None


def draft_contact_list(list_id, contact_ids=None, feedback=None):
    """Zadanie w tle: Claude pisze do wszystkich „do napisania” (albo do wskazanych — wtedy od nowa).
    Postęp w _LC_DRAFTING (strona listy odświeża się sama); wpis znika zawsze po zakończeniu."""
    state = _LC_DRAFTING.setdefault(list_id, {"done": 0, "total": 0, "error": None})
    try:
        cl = db.session.get(ContactList, list_id)
        if cl is None:
            return {"error": "nie ma takiej listy"}
        if _ai_client() is None:
            return {"error": "Maile pisze Claude — brak ANTHROPIC_API_KEY w Railway (web → Variables)."}
        q = ListContact.query.filter(ListContact.list_id == cl.id)
        if contact_ids:
            q = q.filter(ListContact.id.in_(contact_ids), ListContact.status.in_(("nowy", "szkic", "gotowy", "blad")))
        else:
            q = q.filter(ListContact.status == "nowy", ListContact.email != "")
        todo = [ct for ct in q.order_by(ListContact.id).all() if ct.email]
        state["total"] = len(todo)
        for ct in todo:
            try:
                draft_contact(cl, ct, feedback)
            except Exception as e:  # jedna osoba nie zatrzymuje reszty
                ct.note = f"Claude nie napisał: {type(e).__name__}: {e}"[:300]
                state["error"] = ct.note
            db.session.commit()
            state["done"] += 1
        return {"info": f"Claude napisał {state['done']} maili — sprawdź je i zatwierdź"}
    finally:
        _LC_DRAFTING.pop(list_id, None)


# ---------- wysyłka ----------

def _lc_body_with_footer(cl, body):
    footer = M(cl.market).get("campaign_footer", "")
    return body if not footer.strip() or footer.strip() in body else body.rstrip() + footer


def lc_send(cl, ct):
    """Wysyła mail do jednej osoby. Zwraca None albo opis problemu (wtedy nic nie wyszło)."""
    if ct.status not in LC_SENDABLE:
        return "ta osoba nie czeka na wysyłkę"
    if not (ct.subject or "").strip() or not (ct.body or "").strip():
        return "brak tematu albo treści"
    if not EMAIL_RE.match(ct.email or ""):
        return "brak adresu e-mail — dopisz go przy osobie"
    consent = lc_consent_problem(cl, ct)
    if consent:
        return consent
    reason = lc_skip_reason(ct.email, exclude_id=ct.id)
    if reason:
        ct.status, ct.note = "pominiety", reason
        return reason
    problem = lc_sender_problem(cl)
    if problem:
        return problem
    # zajęcie w bazie PRZED wysyłką: „Wyślij teraz” i kolejka w tej samej chwili nie wyślą tego samego maila dwa razy
    # przy okazji rezerwujemy odstęp kolejki (last_sent_at) — kolejka nie wyśle kolejnego maila równolegle
    claimed = (ListContact.query.filter(ListContact.id == ct.id, ListContact.status.in_(LC_SENDABLE))
               .update({"status": "wysylanie", "sent_at": datetime.utcnow()}, synchronize_session=False))
    if claimed:
        cl.last_sent_at = datetime.utcnow()
    db.session.commit()
    if not claimed:
        db.session.refresh(ct)
        return "ten mail już wychodzi albo wyszedł"
    db.session.refresh(ct)
    sender = _lc_sender(cl)
    unsub = {"lt": "NE", "de": "NEIN"}.get(cl.market, "NIE")
    err = _smtp_send(ct.email, ct.subject, _lc_body_with_footer(cl, ct.body), sender["name"], sender=sender,
                     headers={"List-Unsubscribe": "<mailto:{login}?subject=" + unsub + ">"})
    now = datetime.utcnow()
    cl.last_sent_at = now
    if err:
        ct.status, ct.note, ct.sent_at = "blad", err[:300], now
        return err
    ct.status, ct.note, ct.sent_at = "wyslany", None, now
    ct.message_id = (getattr(_smtp_send, "last_msgid", None) or "")[:400] or None
    return None


def _lc_day_start_utc():
    local = _warsaw_now()
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc).replace(tzinfo=None) if start.tzinfo else start


def lc_sent_today(list_id=None):
    q = ListContact.query.filter(ListContact.sent_at >= _lc_day_start_utc(), ListContact.status.in_(("wyslany", "odpisal")))
    if list_id:
        q = q.filter(ListContact.list_id == list_id)
    return q.count()


def recover_stale_sends():
    """„wysyłanie…” dłużej niż LC_STALE_MIN minut (np. restart w trakcie SMTP): jest kopia w Wysłanych → „wysłany”,
    nie ma → „błąd” z prośbą o sprawdzenie. Nigdy nie wysyłamy ponownie sami — nikt nie dostanie maila dwa razy."""
    limit = datetime.utcnow() - timedelta(minutes=LC_STALE_MIN)
    stale = ListContact.query.filter(ListContact.status == "wysylanie",
                                     db.or_(ListContact.sent_at.is_(None), ListContact.sent_at < limit)).all()
    for ct in stale:
        since = (ct.sent_at or limit) - timedelta(minutes=2)
        copy = (MailMessage.query.execution_options(all_markets=True)
                .filter(MailMessage.folder == "sent", MailMessage.date >= since,
                        MailMessage.to_addrs.ilike(f"%{ct.email}%")).first())
        if copy:
            ct.status, ct.note, ct.message_id = "wyslany", None, (copy.message_id or "")[:400] or None
        else:
            ct.status, ct.note = "blad", ("wysyłka przerwana (restart CRM) — sprawdź w Wysłanych, czy mail wyszedł, "
                                          "zanim wyślesz ponownie")
    if stale:
        db.session.commit()
    return len(stale)


def contact_list_tick():
    """Kolejka: z każdej trwającej listy najwyżej jeden mail, gdy minął odstęp — tylko pon–pt, w godzinach listy,
    w dziennych limitach, tylko zatwierdzone, nigdy równolegle z trwającą wysyłką. Bez zatwierdzonych lista staje
    (pauza / koniec)."""
    if not _LC_LOCK.acquire(blocking=False):
        return
    try:
        recover_stale_sends()
        local = _warsaw_now()
        for cl in ContactList.query.filter_by(status="trwa").order_by(ContactList.id).all():
            if local.weekday() >= 5 or not ((cl.hour_from or 0) <= local.hour < (cl.hour_to or 24)):
                continue
            interval = 3600.0 / max(1, min(LC_MAX_RATE, cl.rate_per_hour or 1))
            if cl.last_sent_at and (datetime.utcnow() - cl.last_sent_at).total_seconds() < interval:
                continue
            if lc_sent_today(cl.id) >= (cl.daily_max or 0) or lc_sent_today() >= LC_DAILY_MAX:
                continue
            if ListContact.query.filter_by(list_id=cl.id, status="wysylanie").count():
                continue  # trwa wysyłka (np. „Wyślij teraz”) — kolejka czeka
            ct = next((x for x in ListContact.query.filter_by(list_id=cl.id, status="gotowy").order_by(ListContact.id)
                       if not lc_consent_problem(cl, x) and EMAIL_RE.match(x.email or "")), None)
            if ct is None:
                waiting = ListContact.query.filter(ListContact.list_id == cl.id,
                                                   ListContact.status.in_(("nowy", "szkic", "wysylanie"))).count()
                cl.status = "pauza" if waiting else "koniec"
            else:
                lc_send(cl, ct)
            db.session.commit()
    finally:
        _LC_LOCK.release()


_LC_UNSUB = re.compile(r"(?is)^\W*(nein|ne|nie|no|stop)\b|abmelden|austragen|kein interesse|unsubscribe|nicht mehr kontaktieren")


def check_list_replies():
    """Mail od osoby z listy po naszej wysyłce (zsynchronizowany w Poczcie) → „odpisał(a)” + dzwonek."""
    sent = ListContact.query.filter(ListContact.status == "wyslany", ListContact.sent_at.isnot(None)).all()
    if not sent:
        return 0
    by_email = {}
    for ct in sent:
        by_email.setdefault(ct.email.lower(), []).append(ct)
    since = min(ct.sent_at for ct in sent)
    rows = (MailMessage.query.execution_options(all_markets=True)
            .filter(MailMessage.folder == "in", MailMessage.date >= since,
                    db.func.lower(MailMessage.from_addr).in_(list(by_email)))
            .order_by(MailMessage.date).all())
    n = 0
    for row in rows:
        for ct in by_email.get((row.from_addr or "").lower(), []):
            if ct.status != "wyslany" or not row.date or row.date < ct.sent_at:
                continue
            text = (row.body_text or row.snippet or "").strip()
            ct.status, ct.replied_at = "odpisal", row.date
            ct.reply_snippet = re.sub(r"\s+", " ", text)[:600] or (row.subject or "")[:600]
            if _LC_UNSUB.search(text[:300]):
                ct.note = "prosi, żeby więcej nie pisać"
            who = ct.company or ct.name or ct.email
            notify([ct.clist.sender_id, ct.clist.created_by], "lista", f"↩️ {who} odpisał(a) — lista „{ct.clist.name}”",
                   ct.reply_snippet[:300])
            n += 1
    if n:
        db.session.commit()
    return n


def _contact_list_worker():
    time.sleep(45)
    last_replies = 0.0
    while True:
        try:
            with app.app_context():
                contact_list_tick()
                if time.time() - last_replies > 600:  # odpowiedzi co 10 minut
                    check_list_replies()
                    last_replies = time.time()
                db.session.remove()
        except Exception:
            app.logger.exception("listy_kontaktow")
        time.sleep(60)


if os.environ.get("CONTACT_LISTS", "1") != "0":
    _start_worker("listy", _contact_list_worker)


# ---------- lead z odpowiedzi ----------

def lead_from_contact(cl, ct, user_id):
    """Lead z osoby z listy (zwykle po odpowiedzi) — z historią: co wysłaliśmy i co odpisała. Gdy adres jest już
    leadem, tylko podpinamy."""
    existing = _lc_lead_by_email(ct.email)
    if existing:
        ct.lead_id = existing.id
        db.session.commit()
        return existing
    code = cl.market
    lines = [f"📇 Z listy „{cl.name}” (plik {cl.filename or '—'})."]
    lines += [f"{k}: {v}" for k, v in ct.row().items() if v][:25]
    lead = Lead(company=(ct.company or ct.name or ct.email)[:200], contact_name=(ct.name or "")[:200] or None,
                contact_email=ct.email, contact_phone=(ct.phone or "")[:60] or None, location=(ct.city or "")[:200] or None,
                stage="Nowy", assigned_to=cl.sender_id or user_id, source=f"Lista: {cl.name}"[:100], market=code,
                currency=M(code)["currency"], notes="\n".join(lines)[:4000])
    db.session.add(lead)
    db.session.flush()
    db.session.add(StageHistory(lead_id=lead.id, from_stage=None, to_stage="Nowy", changed_by=user_id))
    if ct.sent_at:
        db.session.add(Activity(lead_id=lead.id, kind="email", done=True, done_at=ct.sent_at, assigned_to=cl.sender_id,
                                notes=f"📇 Mail z listy „{cl.name}” do {ct.email}\nTemat: {ct.subject}\n---\n{(ct.body or '')[:3000]}"))
    if ct.replied_at:
        db.session.add(Activity(lead_id=lead.id, kind="note", done=True, done_at=ct.replied_at, assigned_to=cl.sender_id,
                                notes=f"↩️ Odpowiedź ({to_local(ct.replied_at):%d.%m.%Y %H:%M}):\n{ct.reply_snippet or ''}"))
    ct.lead_id = lead.id
    db.session.commit()
    return lead


# ---------- strony ----------

def _lc_get(lid):
    cl = db.session.get(ContactList, lid)
    if cl is None or (len(markets.MARKETS) > 1 and cl.market != current_market()):
        abort(404)
    return cl


def contact_list_stats(cl):
    counts = {k: 0 for k in LC_STATUSES}
    for ct in cl.contacts:
        counts[ct.status] = counts.get(ct.status, 0) + 1
    return {"counts": counts, "total": len(cl.contacts), "drafting": _LC_DRAFTING.get(cl.id),
            "today": lc_sent_today(cl.id),
            "draftable": sum(1 for ct in cl.contacts if ct.status == "nowy" and ct.email),
            "no_email": sum(1 for ct in cl.contacts if ct.status not in ("pominiety",) and not ct.email),
            "needs_consent": lc_needs_consent(cl),
            "with_consent": sum(1 for ct in cl.contacts if (ct.consent or "").strip())}


# ---------- widok „Arkusz”: lista jak w Excelu, zmiana w komórce zapisuje się od razu ----------

LC_SHEET_MAX = 1500  # tyle wierszy pokazuje arkusz naraz (więcej — wyszukiwanie albo pobranie do Excela)
LC_STATUS_SUGGEST = ("Do sprawdzenia", "Do zadzwonienia", "Do napisania", "Zadzwoniono", "Zgoda na mail", "Oferta wysłana",
                     "Rozmowa", "Partner", "Nie zainteresowany", "Nie kontaktować")
_LC_TONES = (("red", re.compile(r"(?i)nie kontaktowa|nie zainteresowan|kein interesse|nicht kontakt|abgelehnt|do not contact|"
                                r"wypisan|odrzuc")),
             ("green", re.compile(r"(?i)partner|zgoda|wygran|umow|klient")),
             ("blue", re.compile(r"(?i)rozmow|zadzwoniono|oferta|spotkan|odpisa|zaprosz")),
             ("yellow", re.compile(r"(?i)^do |sprawdz|czeka")))
_LC_FIELD_LEN = {"name": 200, "company": 200, "phone": 60, "city": 120}


def lc_tone(value):
    return next((tone for tone, rx in _LC_TONES if rx.search(value or "")), "")


def lc_sheet_columns(cl):
    """Kolumny arkusza: z pliku (w tej samej kolejności) + dopisane później. W DE zawsze jest gdzie wpisać e-mail i zgodę.
    Zwraca (kolumny, {kolumna: rola}) — rola to e-mail, firma, osoba, telefon, miasto, zgoda albo status."""
    cols = json.loads(cl.columns or "[]")
    for ct in cl.contacts:
        cols += [k for k in ct.row() if k not in cols]
    roles = _lc_find_columns(cols, [])
    extra = ([] if "email" in roles else ["E-mail"]) + ([] if "consent" in roles or not lc_needs_consent(cl) else ["Zgoda na mail"])
    if extra:
        cols += [c for c in extra if c not in cols]
        roles = _lc_find_columns(cols, [])
    return cols, {cols[i]: r for r, i in roles.items() if r not in ("first", "last")}


def lc_cell_value(ct, col, role, row=None):
    if role == "email":
        return ct.email or ""
    if role == "consent":
        return ct.consent or ""
    v = (ct.row() if row is None else row).get(col, "")
    return "" if v is None else str(v)


def lc_cell_html(value, role=None):
    """Komórka do pokazania: link jako krótki przycisk, status jako kolorowa plakietka, reszta jako tekst."""
    from markupsafe import Markup
    v = str(value or "")
    if not v:
        return Markup("")
    if role == "status":
        return Markup('<span class="lc-chip t-{}">{}</span>').format(lc_tone(v), v)
    if v.startswith(("http://", "https://")) and not re.search(r"\s", v.strip()):
        host = re.sub(r"^https?://(www\.)?", "", v.strip()).split("/")[0]
        return Markup('<a href="{}" target="_blank" rel="noopener" title="{}">{} ↗</a>').format(
            v.strip(), v.strip(), "LinkedIn" if "linkedin." in host else host)
    return Markup("{}").format(v)


app.jinja_env.globals["lc_cell_html"] = lc_cell_html


def lc_mail_icon(cl, ct):
    """Mały znak przy wierszu: co z mailem do tej firmy (szczegóły w zakładce Maile)."""
    if ct.status == "pominiety":
        return "⛔", ct.note or "pominięty — nie piszemy"
    if ct.status == "odpisal":
        return "💬", "odpisał(a) na mail"
    if ct.status in ("wyslany", "wysylanie"):
        return "✉️", "mail wysłany"
    if ct.status == "blad":
        return "⚠️", ct.note or "błąd wysyłki"
    if ct.status == "gotowy":
        return "✅", "mail zatwierdzony — czeka na wysyłkę"
    if ct.status == "szkic":
        return "📝", "mail napisany — sprawdź w zakładce Maile"
    if ct.email and not lc_consent_problem(cl, ct):
        return "📨", "jest adres" + (" i zgoda" if lc_needs_consent(cl) else "") + " — mail można napisać w zakładce Maile"
    return "", ""


def lc_mail_ready(cl):
    """Ile firm można już ruszyć mailem (adres, zgoda tam, gdzie trzeba, i nie pominięte)."""
    return sum(1 for ct in cl.contacts if ct.email and ct.status in ("nowy", "szkic", "gotowy", "blad")
               and not lc_consent_problem(cl, ct))


def lc_suggestions(cols, role_of, rows):
    """Podpowiedzi przy wpisywaniu (jak lista rozwijana w Excelu): kolumna statusu i kolumny z powtarzającymi się wartościami."""
    out = {}
    for c in cols:
        vals = [r[c] for r in rows if r.get(c)]
        distinct = list(dict.fromkeys(vals))
        if role_of.get(c) == "status":
            out[c] = list(dict.fromkeys(distinct + list(LC_STATUS_SUGGEST)))
        elif distinct and len(distinct) <= 12 and len(distinct) < len(vals) and max(map(len, distinct)) <= 60:
            out[c] = distinct
    return out


def lc_set_cell(cl, ct, col, value):
    """Jedna komórka arkusza. E-mail, zgoda, firma, osoba, telefon, miasto i status trafiają też tam, gdzie CRM ich szuka
    (wysyłka, zgoda w DE, „Nie kontaktować”). Zwraca opis błędu albo None. Niczego nie wysyła."""
    if not col:
        return "brak nazwy kolumny"
    cols = json.loads(cl.columns or "[]")
    if col not in cols:
        cols.append(col)
        cl.columns = json.dumps(cols, ensure_ascii=False)
    role = lc_sheet_columns(cl)[1].get(col)
    if role == "email":
        new = _lc_email_in(value) if value else ""
        if value and not new:
            return "to nie wygląda na adres e-mail"
        if new != (ct.email or ""):
            if ct.status not in ("nowy", "szkic", "gotowy", "blad", "pominiety"):
                return "do tej osoby mail już wyszedł — adresu nie zmieniamy (dopisz nowy wiersz)"
            reason = lc_skip_reason(new, exclude_id=ct.id) if new else None
            if reason:
                return f"{new}: {reason}"
            ct.email = new
            if new and (ct.note or "").startswith("bez e-maila"):
                ct.note = None
            elif not new and ct.status == "nowy":
                ct.note = "bez e-maila — dopisz adres, gdy go zdobędziesz"
        value = new
    elif role == "consent":
        ct.consent = value[:200] or None
    elif role in _LC_FIELD_LEN:
        setattr(ct, role, value[:_LC_FIELD_LEN[role]])
    elif role == "status":
        skip = _lc_status_skip(value)
        if skip and ct.status in ("nowy", "szkic", "gotowy", "blad"):
            ct.status, ct.note = "pominiety", skip
        elif not skip and ct.status == "pominiety" and (ct.note or "").startswith(_LC_STATUS_NOTE):
            ct.status = "szkic" if (ct.body or "").strip() else "nowy"  # zatwierdzenie trzeba dać jeszcze raz
            ct.note = None if ct.email else "bez e-maila — dopisz adres, gdy go zdobędziesz"
    row = ct.row()
    if value:
        row[col] = value
    else:
        row.pop(col, None)
    ct.data = json.dumps(row, ensure_ascii=False)
    return None


@app.route("/crm/listy", methods=["GET", "POST"])
def crm_contact_lists():
    user = get_current_user(request)
    error = None
    if request.method == "POST":
        f = request.files.get("file")
        try:
            sender_id = _assistant_resolve_user(request.form.get("sender"), user["id"])
            cl, counts = create_contact_list(request.form.get("name", ""), getattr(f, "filename", "") or "",
                                             f.read() if f else b"", request.form.get("instruction", ""), sender_id,
                                             user["id"])
            return redirect(url_for("crm_contact_list", lid=cl.id, dodane=counts["dodane"],
                                    pominiete=counts["pominiete"], powtorki=counts["powtorki"]))
        except ValueError as e:
            db.session.rollback()
            error = str(e)
        except Exception as e:
            db.session.rollback()
            error = f"Nie udało się wczytać pliku: {type(e).__name__}: {e}"[:300]
    q = ContactList.query.order_by(ContactList.created_at.desc())
    if len(markets.MARKETS) > 1:
        q = q.filter(ContactList.market == current_market())
    lists = q.all()
    return render_template("crm/listy.html", lists=lists, stats={c.id: contact_list_stats(c) for c in lists},
                           error=error, form=request.form, ai_ready=bool(_ai_client()), users=USERS, me=user)


@app.route("/crm/listy/<int:lid>", methods=["GET", "POST"])
def crm_contact_list(lid):
    cl = _lc_get(lid)
    user = get_current_user(request)
    msg = None
    if request.method == "POST":
        view = request.form.get("widok") or request.args.get("widok") or "maile"
    else:
        view = request.args.get("widok") or "arkusz"
    if request.method == "POST":
        action = request.form.get("action")
        if action == "pisz":
            if cl.id in _LC_DRAFTING:
                msg = ("ok", "Claude już pisze — strona odświeża się sama.")
            elif _ai_client() is None:
                msg = ("err", "Maile pisze Claude — brak ANTHROPIC_API_KEY w Railway (web → Variables).")
            else:
                _LC_DRAFTING[cl.id] = {"done": 0, "total": 0, "error": None}  # zanim wątek ruszy — strona już wie
                _start_job("Claude pisze maile z listy", draft_contact_list, cl.id)
                return redirect(url_for("crm_contact_list", lid=cl.id, widok="maile"))
        elif action == "zatwierdz_wszystkie":
            n, no_consent = 0, 0
            for ct in cl.contacts:
                if ct.status == "szkic" and (ct.body or "").strip():
                    if lc_consent_problem(cl, ct):
                        no_consent += 1
                        continue
                    ct.status, ct.approved_at = "gotowy", datetime.utcnow()
                    n += 1
            db.session.commit()
            msg = ("ok", f"Zatwierdzono {n} maili." + (f" {no_consent} bez wpisanej zgody — czekają." if no_consent else ""))
        elif action == "start":
            ready = sum(1 for ct in cl.contacts if ct.status == "gotowy" and not lc_consent_problem(cl, ct))
            if not ready:
                msg = ("err", "Najpierw zatwierdź maile — kolejka wysyła tylko zatwierdzone.")
            elif lc_sender_problem(cl):
                msg = ("err", lc_sender_problem(cl))
            else:
                cl.status, cl.started_at = "trwa", cl.started_at or datetime.utcnow()
                db.session.commit()
                return redirect(url_for("crm_contact_list", lid=cl.id, widok="maile"))
        elif action == "pauza" and cl.status == "trwa":
            cl.status = "pauza"
            db.session.commit()
            return redirect(url_for("crm_contact_list", lid=cl.id, widok="maile"))
        elif action == "ustawienia":
            try:
                cl.rate_per_hour = max(1, min(LC_MAX_RATE, int(request.form.get("rate", cl.rate_per_hour))))
                cl.hour_from = max(0, min(23, int(request.form.get("hour_from", cl.hour_from))))
                cl.hour_to = max(cl.hour_from + 1, min(24, int(request.form.get("hour_to", cl.hour_to))))
                cl.daily_max = max(1, min(200, int(request.form.get("daily_max", cl.daily_max))))
            except ValueError:
                msg = ("err", "Tempo, godziny i limit muszą być liczbami.")
            if "instruction" in request.form:
                cl.instruction = request.form.get("instruction", "").strip()[:4000]
            if request.form.get("sender"):
                cl.sender_id = _assistant_resolve_user(request.form.get("sender"), cl.sender_id)
            db.session.commit()
            msg = msg or ("ok", "Zapisano ustawienia listy.")
        elif action == "test":
            me = USERS_BY_ID.get(user["id"], user)
            ct = next((c for c in cl.contacts if c.status in LC_SENDABLE and (c.body or "").strip()), None)
            if not me.get("email"):
                msg = ("err", "Twoje konto nie ma firmowego e-maila — uzupełnij go w Profilu.")
            elif ct is None:
                msg = ("err", "Nie ma jeszcze żadnego napisanego maila do przetestowania.")
            elif lc_sender_problem(cl):
                msg = ("err", lc_sender_problem(cl))
            else:
                sender = _lc_sender(cl)
                err = _smtp_send(me["email"], "[TEST] " + ct.subject, _lc_body_with_footer(cl, ct.body), sender["name"],
                                 sender=sender)
                msg = ("err", f"Test nie wyszedł: {err}") if err else ("ok", f"Test (mail do {ct.email}) wysłany na {me['email']}.")
        elif action == "uzupelnij":  # kolejna wersja pliku — lista rośnie
            f = request.files.get("file")
            try:
                c = merge_contact_list_file(cl, getattr(f, "filename", "") or "", f.read() if f else b"")
                msg = ("ok", f"Z pliku: {c['dodane']} nowych, {c['zaktualizowane']} zaktualizowanych, {c['bez_zmian']} bez zmian"
                             + (f", {c['pominiete']} pominiętych" if c["pominiete"] else "")
                             + (f", {c['powtorki']} powtórek w pliku" if c["powtorki"] else "") + ". Nikogo nie usunięto.")
            except ValueError as e:
                db.session.rollback()
                msg = ("err", str(e))
            except Exception as e:
                db.session.rollback()
                msg = ("err", f"Nie udało się wczytać pliku: {type(e).__name__}: {e}"[:300])
        elif action == "dodaj":  # ręcznie jedna firma / osoba
            fields = {"Firma": request.form.get("company", ""), "Osoba": request.form.get("name", ""),
                      "E-mail": request.form.get("email", ""), "Telefon": request.form.get("phone", "")}
            fields.update(parse_fields_text(request.form.get("fields", "")))
            fields = {k: v.strip() for k, v in fields.items() if (v or "").strip()}
            if not (fields.get("Firma") or fields.get("Osoba") or fields.get("E-mail")):
                msg = ("err", "Wpisz co najmniej firmę, osobę albo e-mail.")
            else:
                c = upsert_list_contacts(cl, [contact_row_from_fields(fields)], list(fields))
                db.session.commit()
                msg = ("ok", "Dodano do listy." if c["dodane"] or c["pominiete"] else "Ta firma / osoba już była — zaktualizowano dane.")
        elif action == "kolumna":  # nowa kolumna w arkuszu (lista rośnie także w szerz)
            name = " ".join(request.form.get("col", "").split())[:200]
            cols = json.loads(cl.columns or "[]")
            if not name:
                msg = ("err", "Wpisz nazwę kolumny.")
            elif name in lc_sheet_columns(cl)[0]:
                msg = ("err", f"Kolumna „{name}” już jest.")
            else:
                cl.columns = json.dumps(cols + [name], ensure_ascii=False)
                db.session.commit()
                msg = ("ok", f"Dodano kolumnę „{name}” — kliknij komórkę, żeby coś wpisać.")
        elif action == "usun":
            if any(ct.status in ("wyslany", "odpisal", "blad") for ct in cl.contacts):
                msg = ("err", "Z tej listy wyszły już maile — nie usuwamy jej, żeby nikt nie dostał drugiego maila.")
            else:
                db.session.delete(cl)
                db.session.commit()
                return redirect(url_for("crm_contact_lists"))
    st = contact_list_stats(cl)
    imported = {k: request.args.get(k) for k in ("dodane", "pominiete", "powtorki")
                if request.args.get(k) not in (None, "", "0")}
    if view == "arkusz":
        cols, role_of = lc_sheet_columns(cl)
        rows = [(ct, {c: lc_cell_value(ct, c, role_of.get(c), r) for c in cols}) for ct, r in ((x, x.row()) for x in cl.contacts)]
        status_col = next((c for c, r in role_of.items() if r == "status"), None)
        status_counts = {}
        for _, vals in rows:
            if status_col and vals.get(status_col):
                status_counts[vals[status_col]] = status_counts.get(vals[status_col], 0) + 1
        sugg = lc_suggestions(cols, role_of, [v for _, v in rows])
        total_all = len(rows)
        # szukanie i status po stronie serwera — przy dużej liście arkusz pokazuje tylko część wierszy naraz
        sq = " ".join(request.args.get("q", "").lower().split())
        sv = request.args.get("s", "")
        if sq:
            rows = [(ct, v) for ct, v in rows if all(w in " ".join(v.values()).lower() for w in sq.split())]
        if sv and status_col:
            rows = [(ct, v) for ct, v in rows if v.get(status_col) == sv]
        return render_template("crm/lista_arkusz.html", cl=cl, st=st, cols=cols, role_of=role_of,
                               rows=rows[:LC_SHEET_MAX], total=len(rows), total_all=total_all, sq=sq, sv=sv,
                               truncated=total_all > LC_SHEET_MAX, status_col=status_col,
                               status_counts=sorted(status_counts.items(), key=lambda kv: -kv[1]), sugg=sugg,
                               icons={ct.id: lc_mail_icon(cl, ct) for ct, _ in rows[:LC_SHEET_MAX]},
                               mail_ready=lc_mail_ready(cl), msg=msg, imported=imported,
                               added=request.form.get("action") == "dodaj" and bool(msg) and msg[1].startswith("Dodano"))
    flt = request.args.get("f", "")
    q = " ".join(request.args.get("q", "").lower().split())
    contacts = [c for c in cl.contacts if (not flt or c.status == flt)
                and (not q or all(w in " ".join([c.company or "", c.name or "", c.email or "", c.data or ""]).lower()
                                  for w in q.split()))]
    found = len(contacts)
    limit = max(50, min(5000, request.args.get("n", 200, type=int) or 200))
    contacts = contacts[:limit]
    sender = _lc_sender(cl)
    return render_template("crm/lista.html", cl=cl, st=st, contacts=contacts, flt=flt, msg=msg, sender=sender, q=q,
                           found=found, limit=limit,
                           sender_problem=lc_sender_problem(cl),
                           statuses=LC_STATUSES, footer=M(cl.market).get("campaign_footer", "").strip(),
                           users=USERS, ai_ready=bool(_ai_client()), daily_all=LC_DAILY_MAX, max_rate=LC_MAX_RATE,
                           imported=imported, mail_ready=lc_mail_ready(cl))


@app.route("/crm/listy/<int:lid>/k/<int:cid>", methods=["POST"])
def crm_contact_list_item(lid, cid):
    cl = _lc_get(lid)
    ct = db.session.get(ListContact, cid)
    if ct is None or ct.list_id != cl.id:
        abort(404)
    user = get_current_user(request)
    action = request.form.get("action")
    back = url_for("crm_contact_list", lid=cl.id, widok="maile", f=request.form.get("f") or None) + f"#k{ct.id}"
    if action in ("zapisz", "zatwierdz", "wyslij") and ct.status in ("nowy", "szkic", "gotowy", "blad"):
        if "consent" in request.form:
            ct.consent = request.form.get("consent", "").strip()[:200] or None
        if "email" in request.form:
            new = _lc_email_in(request.form.get("email", ""))
            if new != (ct.email or ""):
                reason = lc_skip_reason(new, exclude_id=ct.id) if new else None
                if reason and new:
                    db.session.commit()
                    return redirect(back.split("#")[0] + ("&" if "?" in back else "?") + "err=" + quote(f"{new}: {reason}"[:200]) + f"#k{ct.id}")
                ct.email = new
                ct.note = None if new else "bez e-maila — dopisz adres, gdy go zdobędziesz"
        if "subject" in request.form:
            ct.subject = request.form.get("subject", "").strip()[:300]
            ct.body = request.form.get("body", "").replace("\r\n", "\n").strip()
            if ct.subject and ct.body and ct.status in ("nowy", "blad"):
                ct.status = "szkic"
        if action == "zatwierdz" and ct.subject and ct.body:
            problem = lc_consent_problem(cl, ct) or (None if EMAIL_RE.match(ct.email or "") else "brak adresu e-mail")
            if problem:
                db.session.commit()
                return redirect(back.split("#")[0] + ("&" if "?" in back else "?") + "err=" + quote(problem[:200]) + f"#k{ct.id}")
            ct.status, ct.approved_at = "gotowy", datetime.utcnow()
        if action == "wyslij":
            err = lc_send(cl, ct)
            db.session.commit()
            if err:
                return redirect(back.split("#")[0] + ("&" if "?" in back else "?") + "err=" + quote(err[:200]) + f"#k{ct.id}")
        db.session.commit()
    elif action == "popraw" and ct.status in ("nowy", "szkic", "gotowy", "blad"):
        feedback = request.form.get("feedback", "").strip()[:1000]
        try:
            draft_contact(cl, ct, feedback or None)
        except Exception as e:
            ct.note = f"Claude nie napisał: {type(e).__name__}: {e}"[:300]
        db.session.commit()
    elif action == "pomin" and ct.status in ("nowy", "szkic", "gotowy", "blad"):
        ct.status, ct.note = "pominiety", "pominięty ręcznie"
        db.session.commit()
    elif action == "przywroc" and ct.status == "pominiety":
        reason = lc_skip_reason(ct.email, exclude_id=ct.id)
        if reason:
            ct.note = reason
        else:
            ct.status, ct.note = ("szkic" if (ct.body or "").strip() else "nowy"), None
        db.session.commit()
    elif action == "dane":  # pola własne osoby (np. „Następny krok”, „Status”) — można zmieniać zawsze
        ct.data = json.dumps(parse_fields_text(request.form.get("fields", "")), ensure_ascii=False)
        if "consent" in request.form:
            ct.consent = request.form.get("consent", "").strip()[:200] or None
        db.session.commit()
    elif action == "lead":
        lead = lead_from_contact(cl, ct, user["id"])
        return redirect(url_for("crm_lead_detail", lead_id=lead.id))
    return redirect(back)


@app.route("/crm/listy/<int:lid>/k/<int:cid>/pole", methods=["POST"])
def crm_contact_list_cell(lid, cid):
    """Zapis jednej komórki arkusza (klik w komórkę → wpisujesz → zapisane). Odpowiada JSON-em dla strony."""
    cl = _lc_get(lid)
    ct = db.session.get(ListContact, cid)
    if ct is None or ct.list_id != cl.id:
        abort(404)
    col = " ".join((request.form.get("col") or "").split())[:200]
    value = (request.form.get("value") or "").replace("\r\n", "\n").strip()[:LC_FIELD_MAX]
    err = lc_set_cell(cl, ct, col, value)
    if err:
        db.session.rollback()
        return jsonify({"ok": False, "error": err}), 400
    db.session.commit()
    role = lc_sheet_columns(cl)[1].get(col)
    shown = lc_cell_value(ct, col, role)
    icon, title = lc_mail_icon(cl, ct)
    return jsonify({"ok": True, "value": shown, "html": str(lc_cell_html(shown, role)), "icon": icon,
                    "icon_title": title, "skipped": ct.status == "pominiety", "mail_ready": lc_mail_ready(cl)})


@app.route("/crm/listy/<int:lid>/xlsx")
def crm_contact_list_xlsx(lid):
    """Lista z powrotem do Excela — te same kolumny, co w arkuszu (można potem dograć poprawiony plik)."""
    import openpyxl
    from flask import send_file
    from openpyxl.styles import Font
    cl = _lc_get(lid)
    cols, role_of = lc_sheet_columns(cl)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = (re.sub(r"[\[\]:*?/\\]", " ", cl.name or "").strip() or "Lista")[:31]
    ws.append(cols)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for ct in cl.contacts:
        r = ct.row()
        ws.append([lc_cell_value(ct, c, role_of.get(c), r) for c in cols])
        for cell in ws[ws.max_row]:
            if isinstance(cell.value, str) and cell.value.startswith("="):
                cell.data_type = "s"  # tekst z pliku, nie formuła
    ws.freeze_panes = "B2"
    for i, c in enumerate(cols, 1):
        longest = max([len(c)] + [len(str(ws.cell(r, i).value or "")) for r in range(2, min(ws.max_row, 300) + 1)])
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = min(60, max(10, longest + 2))
    buf = _lc_io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = re.sub(r"[^\w\- ]+", "", cl.name or "lista", flags=re.UNICODE).strip() or "lista"
    return send_file(buf, as_attachment=True, download_name=f"{name}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------- konektor MCP: lista rośnie także z czatu z Claude'em ----------

_LC_TOOL_LABELS = (("company", "Firma"), ("name", "Osoba"), ("email", "E-mail"), ("phone", "Telefon"),
                   ("city", "Miasto"), ("consent", "Zgoda na mail"), ("status", "Status"))


def _lc_brief(cl):
    st = contact_list_stats(cl)
    return {"id": cl.id, "nazwa": cl.name, "rynek": cl.market, "kolejka": cl.status, "osob": st["total"],
            "liczby": st["counts"], "bez_emaila": st["no_email"], "ze_zgoda": st["with_consent"],
            "utworzona": f"{to_local(cl.created_at):%Y-%m-%d}" if cl.created_at else None,
            "kolumny": json.loads(cl.columns or "[]")}


def contact_lists_tool(inp, user):
    """Narzędzie contact_lists: listy z Excela albo osoby jednej listy (z polami z pliku). Tylko odczyt."""
    lid = inp.get("list_id")
    if lid:
        cl = db.session.get(ContactList, int(lid))
        if cl is None:
            return {"error": "nie ma takiej listy — wywołaj contact_lists bez list_id"}
        want, q = str(inp.get("status") or ""), " ".join(str(inp.get("query") or "").lower().split())
        rows = []
        for c in cl.contacts:
            hay = " ".join([c.company or "", c.name or "", c.email or "", c.data or ""]).lower()
            if (want and c.status != want) or (q and not all(w in hay for w in q.split())):
                continue
            rows.append({"id": c.id, "firma": c.company, "osoba": c.name, "email": c.email or None, "telefon": c.phone,
                         "miasto": c.city, "status": c.status, "status_opis": LC_STATUSES.get(c.status),
                         "zgoda_na_mail": c.consent, "uwaga": c.note, "pola": c.row(),
                         "wyslany": f"{to_local(c.sent_at):%Y-%m-%d %H:%M}" if c.sent_at and c.status in ("wyslany", "odpisal") else None,
                         "odpowiedz": c.reply_snippet, "lead_id": c.lead_id})
        offset = max(0, int(inp.get("offset") or 0))
        limit = min(200, max(1, int(inp.get("limit") or 100)))
        return {"lista": _lc_brief(cl), "kontakty": rows[offset:offset + limit], "razem": len(rows)}
    q = ContactList.query.order_by(ContactList.created_at.desc())
    if inp.get("market"):
        q = q.filter(ContactList.market == str(inp["market"]).lower())
    return {"listy": [_lc_brief(c) for c in q.all()]}


def contact_list_upsert_tool(inp, user):
    """Narzędzie contact_list_upsert: dopisuje / aktualizuje osoby na liście (albo zakłada listę). Nic nie wysyła."""
    contacts = inp.get("contacts")
    if not isinstance(contacts, list) or not contacts:
        return {"error": "podaj contacts: lista osób / firm (company, name, email, phone, city, consent, status, fields)"}
    if len(contacts) > 500:
        return {"error": "najwyżej 500 osób naraz — podziel na części"}
    cl = None
    if inp.get("list_id"):
        cl = db.session.get(ContactList, int(inp["list_id"]))
        if cl is None:
            return {"error": "nie ma takiej listy — wywołaj contact_lists"}
    else:
        name = str(inp.get("list_name") or "").strip()[:200]
        if not name:
            return {"error": "podaj list_id istniejącej listy albo list_name nowej"}
        code = str(inp.get("market") or "").lower()
        if code not in markets.MARKETS:
            if len(markets.MARKETS) > 1:
                return {"error": f"podaj market nowej listy: {', '.join(markets.MARKETS)} (de = Niemcy)"}
            code = DEFAULT_MARKET
        cl = ContactList.query.filter_by(name=name, market=code).first()
        if cl is None:
            cl = ContactList(name=name, market=code, sender_id=(user or {}).get("id") or USERS[0]["id"],
                             instruction=str(inp.get("instruction") or "").strip()[:4000], columns="[]",
                             created_by=(user or {}).get("id"))
            db.session.add(cl)
            db.session.flush()
    rows, header = [], []
    for c in contacts:
        if not isinstance(c, dict):
            continue
        fields = {str(k)[:80]: v for k, v in dict(c.get("fields") or {}).items()}
        for key, label in _LC_TOOL_LABELS:
            if c.get(key):
                fields.setdefault(label, str(c[key]))
        fields = {k: (str(v) if not isinstance(v, str) else v).strip()[:500] for k, v in fields.items() if v not in (None, "")}
        if not fields:
            continue
        header += [k for k in fields if k not in header]
        rows.append(contact_row_from_fields(fields))
    counts = upsert_list_contacts(cl, rows, header)
    db.session.commit()
    return dict(counts, lista=_lc_brief(cl),
                info="Zapisane w CRM (Kampanie → Listy z Excela). Nic nie zostało wysłane — maile pisze i wysyła człowiek.")
