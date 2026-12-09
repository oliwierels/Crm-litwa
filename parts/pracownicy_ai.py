# Część crm.py — wspólna dla CRM PL i CRM LT/DE (ten sam plik w obu repozytoriach; zmiana tutaj = zmiana w obu).
# Wczytywana przez _include("pracownicy_ai") tuż przed db.create_all() — działa w przestrzeni nazw crm.py.
# Temat: PRACOWNICY AI — agenci, którzy sami realizują zlecenia (np. outreach do agencji), bez zatwierdzania maili.
#
# Jak to działa:
# - NIE MA jednego procesu w kodzie. Pracownik pracuje według ZLECEŃ: człowiek opisuje (albo dyktuje) pomysł, Claude go
#   opracowuje, dopytuje o szczegóły i robi plan — zadania, umiejętności (skille) i zasady do każdego zadania, mierzalne
#   cele, ryzyka i jak je ograniczamy, pomysły do przetestowania. Dopiero zatwierdzone zlecenie trafia do pracownika
#   (opracowanie i widoki: parts/pracownicy_ai_zlecenia.py).
# - WERYFIKATOR: każdy mail i każda oferta pracownika najpierw idzie do sprawdzenia (Claude, aiw_review). Błąd → nic nie
#   wychodzi, pracownik dostaje uwagi i poprawia. Weryfikator niedostępny → wysyłka wstrzymana (bezpieczniej).
# - Twarde limity pilnuje KOD, a nie model: dni i godziny pracy, ile maili dziennie do firm bez odpowiedzi, odstęp między
#   mailami, ile maili bez odpowiedzi do jednej firmy i co ile dni, lista „nie kontaktować” (odpowiedź „NIE” / „nie
#   piszcie” CRM zamienia sam), adresy, które prowadzi już zespół w CRM. Wstrzymany pracownik (nowy zawsze startuje
#   wstrzymany) ani pracownik bez zatwierdzonego zlecenia nic nie wyśle.
# - ARTEFAKTY: pracownik tworzy w CRM co chce i ile chce — raporty, tabele, analizy, strony HTML, grafiki, pliki — bez
#   narzuconego formatu (zapisz_artefakt). Strony i pliki otwierają się w piaskownicy (bez dostępu do CRM).
# - lista firm (opcjonalna — gdy zlecenie dotyczy kontaktu z firmami): etapy nowa → napisano → odpowiedź →
#   zainteresowana → oferta → umowa (albo odmowa / nie kontaktować); zainteresowana firma dostaje leada w CRM.
# - agent (Claude w Managed Agents, pilotaż od stycznia) łączy się przez osobny konektor /mcp-pracownik/<id> z WŁASNYM
#   kluczem pracownika (aiw_token — nie MCP_SECRET) i widzi TYLKO narzędzia pracownika (aiw_tools): bez zwykłego
#   send_email, bez zmian w leadach, bez dostępu do innych pracowników i do zwykłego konektora /mcp/<osoba>.
# - LinkedIna pracownik nie obsługuje (regulamin LinkedIna zabrania botów) — przygotowuje wiadomości dla człowieka.
# Opis dla ludzi i plan pilotażu: docs/PRACOWNICY_AI.md.
import base64 as _aiw_b64
import binascii as _aiw_binascii

AIW_STAGES = [("nowa", "Nowa"), ("napisano", "Napisano"), ("odpowiedz", "Odpowiedź"),
              ("zainteresowana", "Zainteresowana"), ("oferta", "Oferta"), ("umowa", "Umowa"),
              ("odmowa", "Odmowa"), ("nie_kontaktowac", "Nie kontaktować"), ("zly_adres", "Zły adres")]
AIW_STAGE_LABELS = dict(AIW_STAGES)
AIW_PROGRESS = ["nowa", "napisano", "odpowiedz", "zainteresowana", "oferta", "umowa"]  # kolejność postępu
AIW_STOP_STAGES = ("odmowa", "nie_kontaktowac", "zly_adres")
AIW_LOG_ICONS = {"mail_out": "📤", "mail_in": "📥", "etap": "🔀", "notatka": "📝", "raport": "📊", "linkedin": "💼",
                 "blokada": "⛔", "system": "⚙️", "oferta": "📄", "firma": "🏢", "cel": "🎯", "korekta": "✏️",
                 "artefakt": "🗂️", "zlecenie": "📋", "wycena": "🧮", "postep": "📈", "potrzeba": "🙋",
                 "eksperyment": "🧪", "odbicie": "↩️"}
AIW_AGENT_KINDS = ("notatka", "raport", "linkedin", "eksperyment")  # wpisy, które agent może dodać sam (zapisz_wpis)
AIW_LANGS = {"pl": "polski", "lt": "litewski", "de": "niemiecki"}
AIW_BRIEF_STATUSES = {"szkic": "Szkic", "opracowanie": "Claude opracowuje…", "pytania": "Pytania od Claude'a",
                      "gotowe": "Plan do zatwierdzenia", "przygot": "Przygotowanie przed startem",
                      "zatwierdzone": "W realizacji", "zakonczone": "Zakończone"}
AIW_ACTIVE_BRIEFS = ("przygot", "zatwierdzone")  # pracownik już nad nimi pracuje (wysyła tylko „zatwierdzone”)
AIW_NEED_KINDS = {"dostep": "Dostęp", "konektor": "Konektor / narzędzie", "skrzynka": "Skrzynka / domena",
                  "dane": "Dane", "decyzja": "Decyzja", "limit": "Limit", "inne": "Inne"}
AIW_NEED_WHO = {"czlowiek": "Człowiek", "crm": "CRM / ustawienie", "pracownik": "Pracownik"}
AIW_SEED_KEY = "ai_workers_seeded"
AIW_CFG_KEY = "ai_worker_cfg:{}"
AIW_BOUNCE_KEY = "ai_worker_bounce_seen:{}"
AIW_CFG_DEFAULTS = {"rozgrzewka": True, "start": 8, "krok": 4, "skrzynka": "", "nadawca": "", "rozgrzewka_od": ""}
# odbicia (zły adres): po 5 odbiciach w 7 dniach i ≥ 8% wysłanych pracownik sam się wstrzymuje (reputacja skrzynki)
AIW_BOUNCE_PAUSE_MIN, AIW_BOUNCE_PAUSE_RATE = 5, 0.08
_AIW_BOUNCE_FROM = re.compile(r"^(mailer-daemon|mailerdaemon|mail-daemon|postmaster)@", re.I)
_AIW_BOUNCE_SUBJECT = re.compile(r"undeliver|delivery status notification|returned mail|mail delivery (failed|subsystem)"
                                 r"|niedostarcz|nie został dostarczony|nicht zustellbar|unzustellbar", re.I)
_AIW_EMAILS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
AIW_MAX_TARGETS_PER_CALL = 200
AIW_MAX_BODY = 8000
AIW_MAX_ARTIFACT_TEXT = 400_000
AIW_MAX_ARTIFACT_BYTES = 5 * 1024 * 1024
AIW_TEXT_FORMATS = ("text", "markdown", "html", "csv", "json")
# model do opracowania zleceń i weryfikacji (bez wpisu: najmocniejszy domyślny Opus)
AIW_MODEL = os.environ.get("AI_WORKER_MODEL", "").strip() or "claude-opus-5-5"
AIW_CHECK_MODEL = os.environ.get("AI_WORKER_CHECK_MODEL", "").strip() or AIW_MODEL
# odpowiedź klienta, która znaczy „nie piszcie więcej” — CRM sam ustawia „nie kontaktować”
_AIW_OPTOUT = re.compile(
    r"^\s*(nie|no|nein|ne|stop|unsubscribe|wypisz|wypisz mnie|rezygnuj[eę])\s*[.!]*\s*$"
    r"|nie\s+(piszcie|pisz|wysyłajcie|kontaktujcie)|proszę\s+(mnie\s+)?(usunąć|wypisać)|usuńcie\s+(mnie|nas|mój|nasz)"
    r"|bitte\s+keine|nicht\s+mehr\s+(kontaktieren|schreiben)|nerašykite|neberašykite",
    re.I)


class AiWorker(db.Model):
    """Pracownik AI: zlecenia, zasady, limity. Agent pracuje tylko przy status == „pracuje”."""
    __tablename__ = "ai_workers"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    role = db.Column(db.Text)  # czym się zajmuje (opis stanowiska)
    status = db.Column(db.String(12), nullable=False, default="wstrzymany")  # wstrzymany | pracuje
    market = db.Column(db.String(2), nullable=False, default=_default_market)  # język i rynek maili
    sender_id = db.Column(db.Integer)  # z czyjej skrzynki wychodzą maile i czyj jest podpis
    rules = db.Column(db.Text)  # zasady ogólne pracownika (ton, styl) — szczegóły są w zleceniach
    max_per_day = db.Column(db.Integer, default=15)  # maile dziennie do firm, które jeszcze nie odpisały
    hour_from = db.Column(db.Integer, default=9)  # godziny pracy (czas warszawski)
    hour_to = db.Column(db.Integer, default=17)
    weekdays_only = db.Column(db.Boolean, default=True)
    min_gap_min = db.Column(db.Integer, default=10)  # odstęp między dowolnymi dwoma mailami
    max_touches = db.Column(db.Integer, default=3)  # ile maili najwyżej do jednej firmy bez jej odpowiedzi
    days_between = db.Column(db.Integer, default=4)  # dni przerwy między mailami do tej samej firmy bez odpowiedzi
    last_sent_at = db.Column(db.DateTime)
    last_seen_at = db.Column(db.DateTime)  # kiedy agent ostatnio pobrał moje_zadanie
    created_by = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)


class AiWorkerBrief(db.Model):
    """Zlecenie: pomysł człowieka → opracowanie z Claude'em (pytania i odpowiedzi) → plan: zadania, umiejętności,
    zasady, cele, ryzyka, pomysły → zatwierdzenie. Pracownik pracuje tylko według zatwierdzonych zleceń."""
    __tablename__ = "ai_worker_briefs"
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("ai_workers.id"), nullable=False, index=True)
    title = db.Column(db.String(200))
    idea = db.Column(db.Text, nullable=False)  # słowa człowieka (wpisane albo podyktowane)
    status = db.Column(db.String(12), nullable=False, default="szkic")  # AIW_BRIEF_STATUSES
    understanding = db.Column(db.Text)  # „jak rozumiem” — ostatnie streszczenie Claude'a
    rounds = db.Column(db.Text)  # JSON [{"pytania": [...], "odpowiedzi": [...]}]
    plan = db.Column(db.Text)  # JSON planu (zadania, umiejętności, zasady, cele, ryzyka, pomysły, artefakty)
    feedback = db.Column(db.Text)  # JSON [uwagi człowieka do kolejnych wersji planu]
    error = db.Column(db.String(300))
    created_by = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)
    approved_at = db.Column(db.DateTime)
    approved_by = db.Column(db.Integer)


class AiWorkerGoal(db.Model):
    __tablename__ = "ai_worker_goals"
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("ai_workers.id"), nullable=False, index=True)
    brief_id = db.Column(db.Integer, db.ForeignKey("ai_worker_briefs.id"), nullable=True)
    title = db.Column(db.String(200), nullable=False)
    details = db.Column(db.Text)  # jak mierzyć / co jest sukcesem
    target_count = db.Column(db.Integer, default=10)
    success_stage = db.Column(db.String(20))  # ustawione = CRM liczy firmy na tym etapie albo dalej; puste = zapisz_postep
    progress = db.Column(db.Integer, default=0)  # postęp zgłaszany przez pracownika (cel bez etapu)
    note = db.Column(db.Text)  # ostatni komentarz do postępu
    deadline = db.Column(db.Date)
    status = db.Column(db.String(12), nullable=False, default="aktywny")  # aktywny | osiagniety | zakonczony
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    done_at = db.Column(db.DateTime)


class AiWorkerTarget(db.Model):
    """Firma na liście pracownika (dodana przez człowieka albo przez agenta)."""
    __tablename__ = "ai_worker_targets"
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("ai_workers.id"), nullable=False, index=True)
    goal_id = db.Column(db.Integer, db.ForeignKey("ai_worker_goals.id"), nullable=True)
    company = db.Column(db.String(200), nullable=False)
    contact_name = db.Column(db.String(200))
    email = db.Column(db.String(200), index=True)
    phone = db.Column(db.String(60))
    website = db.Column(db.String(300))
    notes = db.Column(db.Text)
    stage = db.Column(db.String(20), nullable=False, default="nowa")
    touches = db.Column(db.Integer, default=0)  # nasze maile od ostatniej odpowiedzi firmy
    last_out_at = db.Column(db.DateTime)
    last_in_at = db.Column(db.DateTime)
    lead_id = db.Column(db.Integer)  # lead w CRM założony, gdy firma się zainteresowała
    msgids = db.Column(db.Text)  # Message-ID naszych maili (follow-up idzie w tym samym wątku)
    added_by = db.Column(db.String(10), default="czlowiek")  # czlowiek | agent
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)


class AiWorkerLog(db.Model):
    """Dziennik pracownika: maile, odpowiedzi, korekty weryfikatora, etapy, blokady, notatki, raporty, LinkedIn."""
    __tablename__ = "ai_worker_log"
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("ai_workers.id"), nullable=False, index=True)
    target_id = db.Column(db.Integer)
    kind = db.Column(db.String(12), nullable=False)
    text = db.Column(db.Text)
    cold = db.Column(db.Boolean, default=False)  # mail do firmy, która jeszcze nie odpisała (liczy się do limitu)
    done = db.Column(db.Boolean, default=False)  # wpis LinkedIn: człowiek już wysłał
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class AiWorkerArtifact(db.Model):
    """Artefakt pracownika: raport, tabela, analiza, strona HTML, grafika, dowolny plik — bez narzuconego formatu."""
    __tablename__ = "ai_worker_artifacts"
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("ai_workers.id"), nullable=False, index=True)
    brief_id = db.Column(db.Integer)
    title = db.Column(db.String(200), nullable=False)
    kind = db.Column(db.String(40))  # dowolna etykieta: raport, tabela, grafika, analiza…
    description = db.Column(db.Text)
    fmt = db.Column(db.String(12), nullable=False, default="text")  # text | markdown | html | csv | json | file
    content = db.Column(db.Text)
    data = db.Column(db.LargeBinary)
    mime = db.Column(db.String(100))
    filename = db.Column(db.String(200))
    version = db.Column(db.Integer, default=1)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)


class AiWorkerNeed(db.Model):
    """Potrzeba pracownika: co przygotować przed startem zlecenia (z planu Claude'a i z kontroli CRM) albo o co pracownik
    sam prosi w trakcie pracy (zglos_potrzebe) — dostęp, konektor, skrzynka, dane, decyzja. Ludzie odhaczają w CRM."""
    __tablename__ = "ai_worker_needs"
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("ai_workers.id"), nullable=False, index=True)
    brief_id = db.Column(db.Integer)
    source = db.Column(db.String(10), nullable=False, default="agent")  # plan | crm | agent
    kind = db.Column(db.String(12), default="inne")  # AIW_NEED_KINDS
    who = db.Column(db.String(10), default="czlowiek")  # AIW_NEED_WHO
    title = db.Column(db.String(300), nullable=False)
    why = db.Column(db.Text)
    blocking = db.Column(db.Boolean, default=False)  # blokuje start zlecenia (wysyłkę)
    status = db.Column(db.String(12), nullable=False, default="otwarte")  # otwarte | zrobione | pominiete
    answer = db.Column(db.Text)  # odpowiedź człowieka (pracownik ją widzi)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    resolved_at = db.Column(db.DateTime)
    resolved_by = db.Column(db.Integer)


PUBLIC_ENDPOINTS.add("mcp_ai_worker")  # konektor pracownika ma własny sekret (nagłówek), nie hasło CRM
_MARKET_FREE_ENDPOINTS.add("mcp_ai_worker")


def aiw_json(text, default):
    try:
        value = json.loads(text) if text else None
    except ValueError:
        value = None
    return value if isinstance(value, type(default)) else default


# ---------- reguły ----------

def aiw_cfg(w):
    """Ustawienia pracownika poza tabelą (rozgrzewka skrzynki, własna skrzynka) — w ustawieniach CRM."""
    cfg = dict(AIW_CFG_DEFAULTS)
    cfg.update(aiw_json(get_setting(AIW_CFG_KEY.format(w.id)), {}))
    return cfg


def aiw_set_cfg(w, **changes):
    cfg = aiw_cfg(w)
    cfg.update(changes)
    set_setting(AIW_CFG_KEY.format(w.id), json.dumps(cfg, ensure_ascii=False))


def aiw_owner(w):
    """Opiekun pracownika (osoba z zespołu): w jego imieniu CRM zakłada leady, a jego dane są w PDF ofert."""
    return USERS_BY_ID.get(w.sender_id) or USERS[0]


def aiw_mailbox_key(w):
    return f"PRACOWNIK{w.id}"


def aiw_sender(w):
    """Nadawca maili pracownika: własna skrzynka pracownika (hasło SMTP_PASS_PRACOWNIK<id> w Railway) albo skrzynka
    opiekuna. Przy własnej skrzynce zimny outreach nie psuje reputacji skrzynek zespołu."""
    owner = aiw_owner(w)
    box = (aiw_cfg(w).get("skrzynka") or "").strip().lower()
    if not box:
        return owner
    return {"id": owner["id"], "name": aiw_mailbox_key(w), "full_name": aiw_cfg(w).get("nadawca") or owner.get("full_name")
            or owner["name"], "email": box, "phone": owner.get("phone") or "", "avatar": owner.get("avatar", "")}


def aiw_box_id(w):
    """Skrzynka, z której naprawdę wychodzą maile pracownika (własna albo opiekuna) — rozgrzewka liczy się per skrzynka."""
    return ((aiw_cfg(w).get("skrzynka") or "").strip() or aiw_owner(w).get("email") or f"user:{w.sender_id}").lower()


def aiw_own_mailbox_problem(w):
    """Własna skrzynka ustawiona, ale bez hasła — inaczej _smtp_send po cichu wysłałby ze wspólnej skrzynki."""
    box = (aiw_cfg(w).get("skrzynka") or "").strip()
    if box and not os.environ.get(f"SMTP_PASS_{aiw_mailbox_key(w)}", "").strip():
        return (f"Skrzynka pracownika {box} nie ma hasła w Railway (SMTP_PASS_{aiw_mailbox_key(w)}) — "
                "nic nie wyślę, dopóki ktoś go nie wpisze.")
    return None


def aiw_daily_cap(w, today_start=None):
    """Dzienny limit zimnych maili z rozgrzewką: nowa skrzynka zaczyna od „start” i co dzień wysyłki dostaje „krok”
    więcej, aż do limitu pracownika — nagły wolumen z nowej skrzynki to prosta droga do spamu."""
    cap = max(0, w.max_per_day or 0)
    cfg = aiw_cfg(w)
    if not cfg.get("rozgrzewka"):
        return cap
    today_start = today_start or _aiw_day_start_utc()
    q = db.session.query(AiWorkerLog.created_at).filter(
        AiWorkerLog.worker_id == w.id, AiWorkerLog.kind.in_(("mail_out", "oferta")), AiWorkerLog.cold.is_(True),
        AiWorkerLog.created_at < today_start)
    try:  # po zmianie skrzynki rozgrzewka od nowa — dni wysyłki starej skrzynki nie rozgrzewają nowej
        q = q.filter(AiWorkerLog.created_at >= datetime.fromisoformat(cfg["rozgrzewka_od"])) if cfg.get("rozgrzewka_od") else q
    except (TypeError, ValueError):
        pass
    rows = q.all()
    days = len({to_local(r[0]).date() for r in rows})
    return min(cap, max(1, int(cfg.get("start") or 1)) + max(0, int(cfg.get("krok") or 0)) * days)


# ---------- potrzeby (przygotowanie przed startem i prośby pracownika) ----------

def aiw_add_need(w, title, why=None, kind="inne", who="czlowiek", blocking=False, source="agent", brief_id=None):
    """Nowa potrzeba (bez duplikatów w obrębie zlecenia). Ta sama potrzeba w dwóch zleceniach to dwa wiersze — każde
    zlecenie czeka na swoją blokadę; człowiek załatwia je jednym kliknięciem (crm_ai_worker_need zamyka bliźniaki)."""
    title = str(title or "").strip()[:300]
    if not title:
        return None
    same = AiWorkerNeed.query.filter_by(worker_id=w.id, status="otwarte", title=title, brief_id=brief_id).first()
    if same:
        if blocking and not same.blocking:
            same.blocking = True
        return same
    twin = AiWorkerNeed.query.filter_by(worker_id=w.id, status="otwarte", title=title).first()
    n = AiWorkerNeed(worker_id=w.id, brief_id=brief_id, source=source, title=title,
                     why=str(why or "").strip()[:4000] or None, kind=kind if kind in AIW_NEED_KINDS else "inne",
                     who=who if who in AIW_NEED_WHO else "czlowiek", blocking=bool(blocking))
    db.session.add(n)
    db.session.flush()
    if twin is None:  # bliźniak z innego zlecenia jest już w dzienniku
        aiw_log(w, "potrzeba", f"{'⛔ ' if n.blocking else ''}{title}" + (f" — {n.why}" if n.why else ""))
    return n


def aiw_unique_needs(needs):
    """Otwarte potrzeby do pokazania: ta sama potrzeba z kilku zleceń raz (blokująca, jeśli któraś blokuje)."""
    out, seen = [], {}
    for n in needs:
        key = (n.worker_id, n.title)
        if key in seen:
            if n.blocking and not seen[key].blocking:
                out[out.index(seen[key])] = seen[key] = n
            continue
        seen[key] = n
        out.append(n)
    return out


def aiw_need_brief(n):
    return {"id": n.id, "co": n.title, "dlaczego": n.why or "", "rodzaj": n.kind, "kto": n.who, "blokuje": bool(n.blocking),
            "status": n.status, "odpowiedz": n.answer or "", "zlecenie_id": n.brief_id, "zrodlo": n.source,
            "kiedy": to_local(n.created_at).strftime("%Y-%m-%d %H:%M")}


def aiw_crm_needs(w):
    """Braki, które CRM widzi sam (bez internetu): skrzynka nadawcy, czy CRM czyta z niej odpowiedzi, klucz Anthropic."""
    out = []
    sender = aiw_sender(w)
    own = aiw_own_mailbox_problem(w)
    login, _pwd = _mailbox_for(sender) if not own else (None, None)
    if own:
        out.append({"co": f"Hasło skrzynki pracownika w Railway: SMTP_PASS_{aiw_mailbox_key(w)}", "dlaczego": own,
                    "rodzaj": "skrzynka", "kto": "czlowiek", "blokuje": True})
    elif not login:
        out.append({"co": f"Skrzynka nadawcy ({sender['name']}) bez hasła SMTP w Railway",
                    "dlaczego": "Bez niej żaden mail pracownika nie wyjdzie.", "rodzaj": "skrzynka", "kto": "czlowiek",
                    "blokuje": True})
    if login:
        try:
            read = {b["login"] for b in mail_boxes()}
        except Exception:
            read = set()
        if login.lower() not in read:
            out.append({"co": f"CRM nie czyta poczty ze skrzynki {login} — dodaj ją do MAILBOXES w Railway",
                        "dlaczego": "Pracownik nie zobaczy odpowiedzi klientów (nowe_odpowiedzi).",
                        "rodzaj": "skrzynka", "kto": "czlowiek", "blokuje": True})
    if _ai_client() is None:
        out.append({"co": "ANTHROPIC_API_KEY w Railway", "dlaczego": "Bez klucza weryfikator nie przepuści żadnego maila.",
                    "rodzaj": "dostep", "kto": "czlowiek", "blokuje": True})
    return out


def aiw_advance_briefs(w):
    """Zlecenie w przygotowaniu bez otwartych blokujących potrzeb — rusza (status „zatwierdzone”)."""
    for b in AiWorkerBrief.query.filter_by(worker_id=w.id, status="przygot").all():
        if not AiWorkerNeed.query.filter_by(brief_id=b.id, status="otwarte", blocking=True).count():
            b.status, b.updated_at = "zatwierdzone", datetime.utcnow()
            aiw_log(w, "zlecenie", f"„{b.title}”: przygotowanie zakończone — pracownik może wysyłać.")


def aiw_fixed_rules(w):
    """Zasady stałe — te same dla każdego pracownika i każdego zlecenia (bezpieczeństwo, nie proces)."""
    who = aiw_owner(w).get("full_name") or aiw_owner(w)["name"]
    return [
        "Pracujesz tylko według zatwierdzonych zleceń: ich zadania, umiejętności i zasady są ważniejsze niż przyzwyczajenia.",
        "Każdy mail i każda oferta przechodzą przez weryfikatora przed wysyłką. Gdy odeśle do poprawki — popraw według "
        "uwag i spróbuj ponownie; nie obchodzisz tego.",
        "Ceny tylko z narzędzia wycena (kalkulator CRM). Nie wymyślasz cen, rabatów ani faktów (o kliencie, o 33Bots, "
        "referencji, liczb) — tylko z danych CRM albo sprawdzonych źródeł.",
        "Jeden mail = jedna firma (jeden adresat), w języku odbiorcy, z podpisem nadawcy.",
        "Ktoś prosi, żeby nie pisać (albo odpisuje „NIE”) — od razu etap nie_kontaktowac, bez dyskusji. CRM robi to też sam.",
        "Nie piszesz na adresy, które są już w CRM: tymi klientami zajmuje się zespół (CRM zablokuje wysyłkę).",
        f"Gdy ktoś zapyta wprost, czy pisze z nim AI, nie zaprzeczasz: korespondencję prowadzi asystent AI zespołu "
        f"33Bots, a {who} może ją w każdej chwili przejąć.",
        "Nie obiecujesz terminów ani dostępności robota: termin zapisujesz w notatce firmy i ustawiasz etap "
        "zainteresowana (CRM zakłada leada) — rezerwację robi zespół.",
        "LinkedIn: nie masz do niego dostępu. Gotową wiadomość zapisujesz wpisem typu linkedin (człowiek wyśle ją ręcznie).",
        "Gdy narzędzie odmówi (limit, godziny, pauza, nie kontaktować) — nie obchodzisz tego innym sposobem.",
        "Na koniec każdej zmiany zapisujesz raport (zapisz_wpis, typ raport): co zrobione, liczby, wnioski, plan.",
    ]


def aiw_agent_prompt(w):
    """Instrukcja (system prompt) agenta — bez procesu: jak pracować, mówią zatwierdzone zlecenia (moje_zadanie)."""
    return (f"Jesteś {w.name}, pracownikiem AI firmy 33Bots (wynajem i sprzedaż robotów humanoidalnych Unitree G1). "
            "Pracujesz samodzielnie: nikt nie zatwierdza Twojej pracy krok po kroku — zanim mail albo oferta wyjdzie, "
            "sprawdza je weryfikator CRM. Każdą zmianę zaczynasz od narzędzia moje_zadanie: są tam Twoje zatwierdzone "
            "zlecenia (cele, zadania, umiejętności, zasady, ryzyka, pomysły), limity, to, co czeka, Twoje artefakty "
            "i ostatnie wpisy z dziennika.\n"
            "Jak pracujesz, ustalają zlecenia — nie ma jednego procesu. Masz dużą swobodę i oczekujemy kreatywności: sam "
            "wymyślasz sposoby dojścia do celu, testujesz różne podejścia i uczysz się z wyników. Masz internet (szukanie "
            "firm, osób, inspiracji), sandbox z kodem (analizy, wykresy, grafiki) i artefakty w CRM: raporty, tabele, "
            "notatki, strony HTML, grafiki, pliki — twórz ich tyle, ile pomaga Tobie i zespołowi (zapisz_artefakt), "
            "i aktualizuj je zamiast mnożyć kopie.\n"
            "Zakres celu traktujesz dosłownie: „wszystkie agencje w Polsce” to wszystkie (setki, tysiące), a nie pierwsze "
            "20 wyników — szukasz dalej, aż wyczerpiesz źródła, i prowadzisz artefakt z pokryciem źródeł. Szukanie idzie "
            "równolegle z wysyłką: limit maili (rozgrzewka skrzynki, dostarczalność) ogranicza wysyłkę, nie szukanie; "
            "przy dużym szukaniu dziel pracę na równoległe wątki, jeśli możesz.\n"
            "Część czasu (segment kreatywny ze zlecenia) poświęcasz na eksperymenty: hipoteza, jak sprawdzić, wynik — "
            "zapisujesz je (zapisz_wpis, typ eksperyment) i wnioski stosujesz.\n"
            "Wąskie gardła zgłaszasz od razu: gdy coś Cię blokuje albo spowalnia (dostęp, skrzynka, konektor, dane, "
            "decyzja handlowa), wywołaj zglos_potrzebe — konkretnie, co i dlaczego — i rób resztę. Odpowiedzi ludzi "
            "zobaczysz w moje_zadanie.\n"
            "Odpowiedzi klientów obsługujesz najpierw (nowe_odpowiedzi). Limitów pilnuje CRM: gdy narzędzie odmówi, nie "
            "obchodź tego — zapisz i rób resztę. Na koniec zmiany raport (zapisz_wpis). Gdy moje_zadanie mówi STOP "
            "(wstrzymany albo bez zleceń) — nic nie rób i zakończ.")


def _aiw_day_start_utc(now=None):
    """Północ dzisiejszego dnia (czas warszawski) w UTC bez strefy — do liczenia „dziś”."""
    now = now or _warsaw_now()
    return datetime.utcnow() - (now - now.replace(hour=0, minute=0, second=0, microsecond=0))


def aiw_sent_today(w, cold_only=True):
    q = AiWorkerLog.query.filter(AiWorkerLog.worker_id == w.id, AiWorkerLog.kind.in_(("mail_out", "oferta")),
                                 AiWorkerLog.created_at >= _aiw_day_start_utc())
    if cold_only:
        q = q.filter(AiWorkerLog.cold.is_(True))
    return q.count()


def aiw_warm(t):
    """Firma odpisała po naszym ostatnim mailu — rozmowa trwa (limit dzienny i przerwy jej nie dotyczą)."""
    return bool(t.last_in_at and (not t.last_out_at or t.last_in_at > t.last_out_at))


def aiw_crm_lead_for(email):
    """Lead w CRM (dowolny etap i rynek) z tym adresem — tym klientem zajmuje się zespół."""
    e = (email or "").strip().lower()
    if not e:
        return None
    return all_markets(Lead.query.filter(db.or_(db.func.lower(Lead.contact_email) == e,
                                                db.func.lower(Lead.contact_email2) == e))).first()


def aiw_do_not_contact(email):
    e = (email or "").strip().lower()
    return bool(e) and AiWorkerTarget.query.filter(db.func.lower(AiWorkerTarget.email) == e,
                                                   AiWorkerTarget.stage == "nie_kontaktowac").count() > 0


def aiw_approved_briefs(w):
    return AiWorkerBrief.query.filter_by(worker_id=w.id, status="zatwierdzone").order_by(AiWorkerBrief.id).all()


def aiw_active_briefs(w):
    """Zlecenia, nad którymi pracownik pracuje: w realizacji i w przygotowaniu (wtedy szuka i przygotowuje, nie wysyła)."""
    return (AiWorkerBrief.query.filter(AiWorkerBrief.worker_id == w.id, AiWorkerBrief.status.in_(AIW_ACTIVE_BRIEFS))
            .order_by(AiWorkerBrief.id).all())


def aiw_time_problem(w, now=None):
    """Czy pracownik może teraz wysyłać (pauza, weekend, godziny). None = może."""
    now = now or _warsaw_now()
    if w.status != "pracuje":
        return "Pracownik jest wstrzymany — nic nie wysyłaj, zakończ pracę."
    if w.weekdays_only and now.weekday() >= 5:
        return "Dziś weekend — maile tylko w dni robocze."
    if not ((w.hour_from or 0) <= now.hour < (w.hour_to or 24)):
        return f"Poza godzinami pracy ({w.hour_from}:00–{w.hour_to}:00 czasu polskiego)."
    return None


def aiw_send_problem(w, t, now=None):
    """Wszystkie twarde limity przed mailem do firmy t. Zwraca opis blokady albo None."""
    problem = aiw_time_problem(w, now)
    if problem:
        return problem
    if not aiw_approved_briefs(w):
        if aiw_active_briefs(w):
            return ("Zlecenie czeka na przygotowanie (otwarte potrzeby w moje_zadanie) — szukaj i przygotowuj, "
                    "ale jeszcze nie wysyłaj.")
        return "Nie masz zatwierdzonego zlecenia — nic nie wysyłaj."
    own = aiw_own_mailbox_problem(w)
    if own:
        return own
    if not (t.email or "").strip():
        return "Ta firma nie ma adresu e-mail — uzupełnij go (zmien_firme) albo pomiń firmę."
    if t.stage in AIW_STOP_STAGES:
        return f"Firma ma etap „{AIW_STAGE_LABELS[t.stage]}” — nie piszemy do niej."
    if aiw_do_not_contact(t.email):
        return "Ten adres jest na liście „nie kontaktować” — nie piszemy."
    lead = aiw_crm_lead_for(t.email)
    if lead and lead.id != t.lead_id:
        who = USERS_BY_ID.get(lead.assigned_to, {}).get("name", "zespół")
        return f"Ten adres jest już w CRM (lead #{lead.id} {lead.company}, opiekun {who}) — tym klientem zajmuje się zespół."
    gap = timedelta(minutes=max(0, w.min_gap_min or 0))
    if w.last_sent_at and datetime.utcnow() - w.last_sent_at < gap:
        left = gap - (datetime.utcnow() - w.last_sent_at)
        return f"Za szybko — następny mail najwcześniej za {max(1, int(left.total_seconds() // 60) + 1)} min."
    if not aiw_warm(t):
        cap = aiw_daily_cap(w)
        if aiw_sent_today(w) >= cap:
            warm_up = " (rozgrzewka skrzynki — limit rośnie z każdym dniem wysyłki)" if cap < (w.max_per_day or 0) else ""
            return f"Dzienny limit {cap} maili do firm bez odpowiedzi wykorzystany{warm_up} — szukaj dalej, wyślesz jutro."
        if (t.touches or 0) >= max(1, w.max_touches or 1):
            return (f"Do tej firmy poszło już {t.touches} maili bez odpowiedzi — odpuść (etap odmowa) "
                    "albo spróbuj innej osoby z tej firmy.")
        if t.last_out_at and datetime.utcnow() - t.last_out_at < timedelta(days=max(0, w.days_between or 0)):
            nxt = to_local(t.last_out_at + timedelta(days=w.days_between))
            return f"Następny mail do tej firmy najwcześniej {nxt:%d.%m %H:%M}."
    return None


# ---------- weryfikator: każdy mail i oferta przed wysyłką ----------

AIW_CHECK_TOOL = {
    "name": "werdykt",
    "description": "Werdykt weryfikatora dla jednej wiadomości do klienta.",
    "input_schema": {"type": "object", "properties": {
        "ok": {"type": "boolean", "description": "true = może wyjść; false = wraca do poprawki"},
        "problemy": {"type": "array", "items": {"type": "string"},
                     "description": "Przy ok=false: co konkretnie jest źle (każdy problem osobno)"},
        "jak_poprawic": {"type": "string", "description": "Przy ok=false: krótko, jak poprawić"},
        "uwagi": {"type": "array", "items": {"type": "string"}, "description": "Drobiazgi, które nie blokują"}},
        "required": ["ok", "problemy"]},
}


def _aiw_check_system(w):
    sender = aiw_sender(w)
    return (
        "Jesteś weryfikatorem w firmie 33Bots (wynajem i sprzedaż robotów humanoidalnych Unitree G1). Sprawdzasz KAŻDY "
        "mail i każdą ofertę pracownika AI, zanim wyjdzie do klienta — szybko i konkretnie. ok=false tylko wtedy, gdy "
        "wiadomość nie powinna wyjść w tej postaci: wymyślone fakty albo liczby; cena, której nie ma w sekcji WYCENY "
        "(z kalkulatora CRM) albo z nią sprzeczna; rabat albo obietnica spoza zasad; obietnica terminu lub dostępności "
        "robota; zły adresat, imię, firma albo forma zwrotu; zły język (oczekiwany: "
        f"{AIW_LANGS.get(w.market, 'polski')} albo język, w którym pisze klient); szablonowe wstawki ([Imię], {{firma}}, "
        f"XXX, TODO); brak podpisu albo podpis inny niż {sender.get('full_name') or sender['name']} / 33Bots; treść "
        "sprzeczna ze zleceniem, zasadami albo wcześniejszą korespondencją; brak odpowiedzi na pytanie klienta; wzmianka "
        "o załączniku, którego nie ma; dane wewnętrzne (inni klienci, marże, CRM, notatki, „pracownik AI”); nachalny "
        "spam, presja, nieuprzejmość; zaprzeczanie, że to AI, gdy klient o to pyta; pisanie do kogoś, kto prosił, żeby "
        "nie pisać. Przy PIERWSZYM mailu do firmy pilnuj też dostarczalności (żeby nie wpadł do spamu): bez skracaczy "
        "linków i najwyżej jeden link, bez załączników, bez WIELKICH LITER i wykrzykników, bez spamowych haseł "
        "(„darmowe”, „gwarancja”, „okazja tylko dziś”), temat bez clickbaitu, krótko (do ok. 150 słów) i z czymś "
        "osobistym o tej firmie, a nie szablon. Drobiazgi stylu nie blokują — ok=true i wpisz je w uwagi.\n"
        + HUMAN_TYPO_RULE)


def _aiw_check_context(w, t, kind, subject, body, reply_to=None, offer=None):
    parts = [f"RODZAJ: {'oferta (mail + PDF w załączniku)' if kind == 'oferta' else 'mail'}",
             f"DO: {t.company} <{t.email}>, osoba: {t.contact_name or '—'}, etap: {AIW_STAGE_LABELS.get(t.stage, t.stage)}, "
             f"nasze maile bez odpowiedzi: {t.touches or 0}"]
    if t.notes:
        parts.append("NOTATKI O FIRMIE:\n" + t.notes[-2000:])
    for b in aiw_approved_briefs(w):
        plan = aiw_json(b.plan, {})
        rules = list(plan.get("zasady") or [])
        for z in plan.get("zadania") or []:
            rules += [f"[{z.get('tytul', 'zadanie')}] {r}" for r in (z.get("zasady") or [])]
        parts.append(f"ZLECENIE „{b.title or plan.get('tytul') or b.id}”: {plan.get('cel_glowny') or b.understanding or ''}\n"
                     + "\n".join(f"- {r}" for r in rules[:40]))
    if w.rules:
        parts.append("ZASADY OGÓLNE PRACOWNIKA:\n" + w.rules[:3000])
    parts.append("ZASADY STAŁE:\n" + "\n".join(f"- {r}" for r in aiw_fixed_rules(w)))
    quotes = AiWorkerLog.query.filter_by(worker_id=w.id, kind="wycena").order_by(AiWorkerLog.id.desc()).limit(6).all()
    parts.append("WYCENY (ostatnie z kalkulatora CRM):\n" + ("\n".join((q.text or "")[:1200] for q in quotes) or "brak"))
    hist = (AiWorkerLog.query.filter(AiWorkerLog.worker_id == w.id, AiWorkerLog.target_id == t.id,
                                     AiWorkerLog.kind.in_(("mail_out", "mail_in", "oferta")))
            .order_by(AiWorkerLog.id.desc()).limit(4).all())
    if hist:
        parts.append("KORESPONDENCJA (od najnowszej):\n" + "\n=====\n".join((h.text or "")[:1500] for h in hist))
    if reply_to is not None:
        parts.append(f"ODPOWIADAMY NA MAIL KLIENTA:\nTemat: {reply_to.subject or ''}\n{(reply_to.body_text or '')[:3000]}")
    parts.append(f"DO SPRAWDZENIA:\nTemat: {subject}\n---\n{body}")
    if offer:
        parts.append("TREŚĆ PDF OFERTY (JSON):\n" + json.dumps(offer, ensure_ascii=False)[:6000])
    return "\n\n".join(parts)


def aiw_review(w, t, kind, subject, body, reply_to=None, offer=None):
    """Weryfikator (Claude). Zwraca {"ok", "problemy", "jak_poprawic", "uwagi"}; niedostępny = nie przepuszcza."""
    if _ai_client() is None:
        return {"ok": False, "niedostepny": True,
                "problemy": ["Weryfikator nie działa: brak ANTHROPIC_API_KEY w Railway — wysyłka wstrzymana."]}
    try:
        res = _ai_forced_tool(AIW_CHECK_MODEL, _aiw_check_system(w),
                              _aiw_check_context(w, t, kind, subject, body, reply_to, offer), AIW_CHECK_TOOL,
                              max_tokens=3000)
    except Exception as e:
        app.logger.exception("aiw_review")
        return {"ok": False, "niedostepny": True,
                "problemy": [f"Weryfikator chwilowo nie działa ({type(e).__name__}) — spróbuj za kilka minut."]}
    clean = lambda xs: [str(x).strip()[:500] for x in (xs or []) if str(x).strip()][:12]  # noqa: E731
    out = {"ok": bool(res.get("ok")), "problemy": clean(res.get("problemy")), "uwagi": clean(res.get("uwagi")),
           "jak_poprawic": str(res.get("jak_poprawic") or "").strip()[:2000]}
    if not out["ok"] and not out["problemy"]:
        out["problemy"] = ["Weryfikator nie przepuścił wiadomości (bez opisu) — przeczytaj ją jeszcze raz pod kątem zasad."]
    return out


def _aiw_reject(w, t, review, what="mail"):
    aiw_log(w, "korekta", f"{t.company}: {what} wrócił do poprawki\n" + "\n".join(f"- {p}" for p in review["problemy"])
            + (f"\nJak poprawić: {review['jak_poprawic']}" if review.get("jak_poprawic") else ""), t)
    db.session.commit()
    return {"error": ("Weryfikator niedostępny — nic nie wyszło, spróbuj później." if review.get("niedostepny")
                      else "Weryfikator odesłał do poprawki — nic nie wyszło. Popraw i wyślij ponownie."),
            "problemy": review["problemy"], "jak_poprawic": review.get("jak_poprawic", "")}


# ---------- działania (te same dla agenta i dla ludzi) ----------

def aiw_log(w, kind, text, target=None, cold=False):
    row = AiWorkerLog(worker_id=w.id, target_id=target.id if target else None, kind=kind,
                      text=(text or "")[:20000], cold=cold)
    db.session.add(row)
    return row


def aiw_set_stage(w, t, stage, who="agent", note=None):
    if stage not in AIW_STAGE_LABELS or stage == t.stage:
        return False
    old = t.stage
    t.stage, t.updated_at = stage, datetime.utcnow()
    aiw_log(w, "etap", f"{t.company}: {AIW_STAGE_LABELS.get(old, old)} → {AIW_STAGE_LABELS[stage]}"
                       f" ({who}){(': ' + note) if note else ''}", t)
    aiw_check_goals(w)
    return True


def aiw_goal_progress(g):
    if g.success_stage in AIW_PROGRESS:  # cel liczony z listy firm
        return AiWorkerTarget.query.filter(AiWorkerTarget.goal_id == g.id,
                                           AiWorkerTarget.stage.in_(AIW_PROGRESS[AIW_PROGRESS.index(g.success_stage):])).count()
    return g.progress or 0


def aiw_check_goals(w):
    """Cel z wynikiem ≥ celu liczbowego — osiągnięty (wpis w dzienniku)."""
    db.session.flush()
    for g in AiWorkerGoal.query.filter_by(worker_id=w.id, status="aktywny").all():
        if g.target_count and aiw_goal_progress(g) >= g.target_count:
            g.status, g.done_at = "osiagniety", datetime.utcnow()
            aiw_log(w, "cel", f"🎉 Cel osiągnięty: {g.title} ({g.target_count})")


def aiw_goal_info(g):
    done = aiw_goal_progress(g)
    left = (g.deadline - to_local(datetime.utcnow()).date()).days if g.deadline else None
    # tempo od powstania celu i prognoza: ile dni do celu przy obecnym tempie (zdąży przed terminem?)
    age_days = max(1.0, (datetime.utcnow() - (g.created_at or datetime.utcnow())).total_seconds() / 86400)
    per_day = done / age_days
    rest = max(0, (g.target_count or 0) - done)
    eta = (-(-rest // per_day) if per_day > 0 else None) if rest else 0
    return {"id": g.id, "cel": g.title, "jak_mierzyc": g.details or "", "ile": g.target_count, "zrobione": done,
            "liczy": (f"CRM: firmy tego celu na etapie „{AIW_STAGE_LABELS[g.success_stage]}” albo dalej"
                      if g.success_stage in AIW_PROGRESS else "Ty: zapisz_postep"),
            "komentarz": g.note or "", "zlecenie_id": g.brief_id, "status": g.status,
            "termin": g.deadline.isoformat() if g.deadline else None, "dni_do_terminu": left,
            "tempo_na_tydzien": round(per_day * 7, 1), "prognoza_dni": int(eta) if eta is not None else None,
            "zdazy": (eta is not None and left is not None and eta <= left) if g.deadline and rest else None,
            "procent": min(100, round(100 * done / g.target_count)) if g.target_count else 0}


def aiw_brief_info(b, full=True):
    plan = aiw_json(b.plan, {})
    out = {"id": b.id, "tytul": b.title or plan.get("tytul") or f"Zlecenie {b.id}", "status": b.status,
           "jak_rozumiem": b.understanding or ""}
    if full:
        out.update(pomysl_czlowieka=b.idea, plan=plan,
                   ustalenia=[{"pytania": r.get("pytania"), "odpowiedzi": r.get("odpowiedzi")}
                              for r in aiw_json(b.rounds, [])],
                   cele=[aiw_goal_info(g) for g in AiWorkerGoal.query.filter_by(brief_id=b.id).order_by(AiWorkerGoal.id)])
    return out


def aiw_counts(w):
    counts = dict(db.session.query(AiWorkerTarget.stage, db.func.count(AiWorkerTarget.id))
                  .filter(AiWorkerTarget.worker_id == w.id).group_by(AiWorkerTarget.stage).all())
    return {k: counts.get(k, 0) for k, _ in AIW_STAGES}


def aiw_target_brief(t):
    return {"id": t.id, "firma": t.company, "osoba": t.contact_name or "", "email": t.email or "",
            "telefon": t.phone or "", "www": t.website or "", "etap": t.stage, "cel_id": t.goal_id,
            "maile_bez_odpowiedzi": t.touches or 0, "odpisala": aiw_warm(t),
            "ostatni_nasz_mail": to_local(t.last_out_at).strftime("%Y-%m-%d %H:%M") if t.last_out_at else None,
            "ostatnia_odpowiedz": to_local(t.last_in_at).strftime("%Y-%m-%d %H:%M") if t.last_in_at else None,
            "lead_id": t.lead_id, "notatki": (t.notes or "")[-1500:]}


def _aiw_clean_email(value):
    e = (value or "").strip().strip("<>").lower()
    return e if EMAIL_RE.match(e) else None


def aiw_add_targets(w, rows, who="czlowiek", goal_id=None):
    """Dodaje firmy (lista dict). Pomija duplikaty (ten sam adres u tego pracownika). Zwraca (dodane, pominięte)."""
    goals = {g.id: g for g in AiWorkerGoal.query.filter_by(worker_id=w.id).all()}
    counted = [g.id for g in goals.values() if g.status == "aktywny" and g.success_stage in AIW_PROGRESS]
    default_goal = goal_id if goal_id in goals else (counted[0] if len(counted) == 1 else None)
    have = {e for (e,) in db.session.query(db.func.lower(AiWorkerTarget.email))
            .filter(AiWorkerTarget.worker_id == w.id, AiWorkerTarget.email.isnot(None)).all()}
    added, skipped = [], []
    for r in rows[:500]:
        company = str(r.get("company") or r.get("firma") or "").strip()[:200]
        raw_email = str(r.get("email") or "").strip()
        email = _aiw_clean_email(raw_email)
        if not company:
            skipped.append({"firma": "", "email": raw_email, "powod": "brak nazwy firmy"})
            continue
        if raw_email and not email:
            skipped.append({"firma": company, "email": raw_email, "powod": "niepoprawny e-mail"})
            continue
        if email and email in have:
            skipped.append({"firma": company, "email": email, "powod": "już jest na liście"})
            continue
        gid = r.get("goal_id") or r.get("cel_id")
        try:
            gid = int(gid) if gid not in (None, "") else default_goal
        except (TypeError, ValueError):
            gid = default_goal
        t = AiWorkerTarget(worker_id=w.id, goal_id=gid if gid in goals else default_goal, company=company,
                           contact_name=str(r.get("contact_name") or r.get("osoba") or "").strip()[:200] or None,
                           email=email, phone=str(r.get("phone") or r.get("telefon") or "").strip()[:60] or None,
                           website=str(r.get("website") or r.get("www") or "").strip()[:300] or None,
                           notes=str(r.get("notes") or r.get("notatki") or "").strip()[:4000] or None, added_by=who)
        if email and aiw_do_not_contact(email):
            t.stage = "nie_kontaktowac"
        db.session.add(t)
        if email:
            have.add(email)
        added.append(t)
    db.session.flush()
    if added:
        aiw_log(w, "firma", f"Dodano firmy ({who}): " + ", ".join(t.company for t in added[:30])
                + (f" i {len(added) - 30} innych" if len(added) > 30 else ""))
    return added, skipped


def aiw_parse_paste(text):
    """Wklejona lista: jedna firma w wierszu — „Firma; e-mail; osoba; telefon; www” (też przecinki / tabulatory)."""
    rows = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in re.split(r"\t|;", line)] if re.search(r"\t|;", line) else \
            [p.strip() for p in line.split(",")]
        row = {"company": parts[0]}
        rest = parts[1:]
        mail = next((p for p in rest if "@" in p), "")
        rest = [p for p in rest if p != mail]
        phone = next((p for p in rest if re.fullmatch(r"[+\d][\d \-()]{6,}", p)), "")
        rest = [p for p in rest if p != phone]
        www = next((p for p in rest if re.search(r"(^https?://|^www\.|\.[a-z]{2,}(/|$))", p, re.I)), "")
        rest = [p for p in rest if p != www]
        row.update(email=mail, phone=phone, website=www, contact_name=rest[0] if rest else "")
        rows.append(row)
    return rows


def aiw_make_lead(w, t):
    """Lead w CRM dla zainteresowanej firmy (raz). Zwraca (lead albo None, błąd albo None)."""
    lead = db.session.get(Lead, t.lead_id) if t.lead_id else None
    if lead:
        return lead, None
    existing = aiw_crm_lead_for(t.email)
    if existing:
        return None, f"ten adres jest już w CRM (lead #{existing.id}) — zespół go prowadzi"
    sender = aiw_owner(w)
    note = f"🤖 Pracownik AI „{w.name}”: firma zainteresowana."
    if t.notes:
        note += "\n" + t.notes[-2000:]
    out, _ = _assistant_execute("create_lead", {
        "company": t.company, "contact_name": t.contact_name, "contact_email": t.email, "contact_phone": t.phone,
        "source": f"Pracownik AI: {w.name}"[:100], "notes": note, "client_type": "agencja"
        if "agenc" in f"{w.role or ''} {t.company}".lower() else None}, sender)
    data = aiw_json(out, {})
    if not data.get("lead_id"):
        return None, data.get("error") or "nie udało się założyć leada"
    lead = db.session.get(Lead, data["lead_id"])
    if lead is not None and getattr(lead, "market", None) != w.market and w.market in markets.MARKETS:
        lead.market = w.market
    t.lead_id = data["lead_id"]
    aiw_log(w, "etap", f"{t.company}: założony lead #{t.lead_id} w CRM", t)
    return lead, None


def aiw_thread_headers(t, reply_to=None):
    """Nagłówki wątku: odpowiedź na mail klienta albo follow-up pod naszym ostatnim mailem."""
    if reply_to is not None and reply_to.message_id:
        refs = " ".join(x for x in ((reply_to.refs or "").strip(), reply_to.message_id) if x)
        return {"In-Reply-To": reply_to.message_id, "References": refs[-1900:]}
    ids = [x for x in (t.msgids or "").split() if x]
    if ids:
        return {"In-Reply-To": ids[-1], "References": " ".join(ids[-8:])}
    return {}


def _aiw_after_send(w, t, warm, msgid):
    now = datetime.utcnow()
    w.last_sent_at = t.last_out_at = t.updated_at = now
    t.touches = 1 if warm else (t.touches or 0) + 1
    if msgid:
        t.msgids = " ".join(([x for x in (t.msgids or "").split() if x] + [msgid])[-10:])
    if t.stage == "nowa":
        t.stage = "napisano"


def _aiw_review_note(review):
    return "\n🛡 Weryfikator: OK" + (" — uwagi: " + "; ".join(review["uwagi"]) if review.get("uwagi") else "")


def aiw_send_mail(w, t, subject, body, reply_to_id=None):
    """Mail pracownika do firmy — limity, potem weryfikator, potem wysyłka. Zwraca dict (ok albo error)."""
    subject = human_text(str(subject or "").strip())[:300]
    body = human_text(str(body or "").replace("\r\n", "\n").strip())
    if not subject or not body:
        return {"error": "wymagane: temat i treść"}
    if len(body) > AIW_MAX_BODY:
        return {"error": f"za długi mail (najwyżej {AIW_MAX_BODY} znaków)"}
    problem = aiw_send_problem(w, t)
    if problem:
        aiw_log(w, "blokada", f"{t.company}: {problem}", t)
        db.session.commit()
        return {"error": problem}
    reply_to = None
    if reply_to_id:
        reply_to = db.session.get(MailMessage, int(reply_to_id))
        if reply_to is None or (reply_to.from_addr or "").strip().lower() != (t.email or "").lower():
            return {"error": "odpowiedz_na: to nie jest mail od tej firmy (id z nowe_odpowiedzi)"}
    review = aiw_review(w, t, "mail", subject, body, reply_to)
    if not review["ok"]:
        return _aiw_reject(w, t, review)
    warm = aiw_warm(t)
    headers = aiw_thread_headers(t, reply_to)
    if not warm:
        headers["List-Unsubscribe"] = "<mailto:{login}?subject=NIE>"
    sender = aiw_sender(w)
    err = _smtp_send(t.email, subject, body, sender["name"], sender=sender, headers=headers)
    if err:
        aiw_log(w, "blokada", f"{t.company}: wysyłka nie powiodła się — {err}", t)
        db.session.commit()
        return {"error": err}
    _aiw_after_send(w, t, warm, _smtp_send.last_msgid)
    aiw_log(w, "mail_out", f"Do: {t.company} <{t.email}>{' (odpowiedź)' if warm else ''}\nTemat: {subject}\n---\n{body}"
            + _aiw_review_note(review), t, cold=not warm)
    if t.lead_id:
        db.session.add(Activity(lead_id=t.lead_id, kind="note", done=True, done_at=datetime.utcnow(),
                                assigned_to=sender["id"],
                                notes=f"🤖 {w.name} wysłał(a) maila do {t.email}\nTemat: {subject}\n---\n{body}"))
    db.session.commit()
    return {"ok": True, "wyslano_do": t.email, "etap": t.stage, "uwagi_weryfikatora": review.get("uwagi", []),
            "zostalo_dzis": max(0, (w.max_per_day or 0) - aiw_sent_today(w))}


def aiw_send_offer(w, t, inp):
    """Oferta PDF (ten sam layout co prepare_offer) — limity, weryfikator, potem wysyłka od razu."""
    subject = str(inp.get("subject") or "").strip()
    body = str(inp.get("body") or "").strip()
    offer_data = inp.get("offer") or {}
    if not subject or not body or not isinstance(offer_data, dict) or not offer_data:
        return {"error": "wymagane: temat, treść i oferta"}
    problem = aiw_send_problem(w, t)
    if problem:
        aiw_log(w, "blokada", f"{t.company}: oferta — {problem}", t)
        db.session.commit()
        return {"error": problem}
    review = aiw_review(w, t, "oferta", subject, body, offer=offer_data)
    if not review["ok"]:
        return _aiw_reject(w, t, review, "oferta")
    lead, err = aiw_make_lead(w, t)
    if err:
        db.session.commit()
        return {"error": err}
    sender, owner = aiw_sender(w), aiw_owner(w)
    out, _ = _assistant_execute("prepare_offer", {  # kontakt w PDF: opiekun pracownika (człowiek, do którego dzwonić)
        "to": t.email, "subject": subject, "body": body, "lead_id": lead.id, "sender": owner["name"],
        "value": inp.get("value"), "offer": offer_data}, owner)
    data = aiw_json(out, {})
    offer = db.session.get(SentOffer, data["offer_id"]) if data.get("offer_id") else None
    if offer is None:
        db.session.commit()
        return {"error": data.get("error") or "nie udało się przygotować oferty"}
    if sender is not owner:
        offer.sender_id = None  # mail z PDF ze skrzynki pracownika: deliver_offer bierze wtedy nadawcę z drugiego argumentu
    warm = aiw_warm(t)
    err, _warning, changes = deliver_offer(offer, sender)
    if err:
        aiw_log(w, "blokada", f"{t.company}: oferta nie wyszła — {err}", t)
        db.session.commit()
        return {"error": err}
    _aiw_after_send(w, t, warm, None)
    if t.stage in AIW_PROGRESS[:AIW_PROGRESS.index("oferta")]:  # nowa / napisano / odpowiedź / zainteresowana
        t.stage = "oferta"
    aiw_log(w, "oferta", f"Oferta {offer.price} netto. Do: {t.company} <{t.email}>\nTemat: {offer.subject}\n---\n"
                         f"{offer.body}" + _aiw_review_note(review), t, cold=not warm)
    aiw_check_goals(w)
    db.session.commit()
    return {"ok": True, "oferta": offer.price, "lead_id": lead.id, "zmiany_w_leadzie": changes,
            "uwagi_weryfikatora": review.get("uwagi", [])}


def aiw_new_replies(w, days=None):
    """Odpowiedzi firm z listy (poczta CRM). Bez days: tylko nowe od ostatniego sprawdzenia — i oznacza je
    (etap „odpowiedź”, „NIE” → nie kontaktować). Z days: wszystkie z ostatnich N dni, nic nie zmienia."""
    if not days:
        aiw_scan_bounces(w)
    targets = AiWorkerTarget.query.filter(AiWorkerTarget.worker_id == w.id, AiWorkerTarget.email.isnot(None)).all()
    by_email = {t.email.lower(): t for t in targets}
    if not by_email:
        return []
    since = datetime.utcnow() - timedelta(days=int(days)) if days else min(t.created_at for t in targets)
    rows = (MailMessage.query.filter(MailMessage.folder == "in", MailMessage.date >= since,
                                     db.func.lower(MailMessage.from_addr).in_(list(by_email)))
            .order_by(MailMessage.date).all())
    out = []
    for m in rows:
        t = by_email.get((m.from_addr or "").lower())
        if t is None or (m.date and t.created_at and m.date < t.created_at):
            continue
        fresh = not t.last_in_at or (m.date and m.date > t.last_in_at)
        if not days and not fresh:
            continue
        item = {"mail_id": m.id, "firma_id": t.id, "firma": t.company, "od": m.from_addr,
                "data": to_local(m.date).strftime("%Y-%m-%d %H:%M") if m.date else None,
                "temat": m.subject or "", "tresc": (m.body_text or m.snippet or "")[:6000]}
        if not days:
            t.last_in_at = m.date or datetime.utcnow()
            t.touches = 0
            aiw_log(w, "mail_in", f"Od: {t.company} <{m.from_addr}>\nTemat: {m.subject or ''}\n---\n"
                                  f"{(m.body_text or m.snippet or '')[:3000]}", t)
            first = (m.body_text or "").strip().split("\n\n")[0][:400]
            if _AIW_OPTOUT.search(m.subject or "") or _AIW_OPTOUT.search(first):
                aiw_set_stage(w, t, "nie_kontaktowac", "CRM", "klient poprosił, żeby nie pisać")
                item["uwaga"] = "Klient poprosił, żeby nie pisać — CRM ustawił „nie kontaktować”. Nie odpisuj."
            elif t.stage in ("nowa", "napisano"):
                aiw_set_stage(w, t, "odpowiedz", "CRM")
        out.append(item)
    db.session.commit()
    return out


def aiw_bounce_guard(w):
    """Za dużo odbić w 7 dni (zły adres) — pracownik sam się wstrzymuje i prosi człowieka o sprawdzenie listy."""
    since = datetime.utcnow() - timedelta(days=7)
    bounces = AiWorkerLog.query.filter(AiWorkerLog.worker_id == w.id, AiWorkerLog.kind == "odbicie",
                                       AiWorkerLog.created_at >= since).count()
    sent = AiWorkerLog.query.filter(AiWorkerLog.worker_id == w.id, AiWorkerLog.kind.in_(("mail_out", "oferta")),
                                    AiWorkerLog.created_at >= since).count()
    if w.status == "pracuje" and bounces >= AIW_BOUNCE_PAUSE_MIN and bounces >= AIW_BOUNCE_PAUSE_RATE * max(1, sent):
        w.status = "wstrzymany"
        aiw_log(w, "system", f"⏸ Wstrzymany automatycznie: {bounces} odbitych maili na {sent} wysłanych w 7 dni — "
                             "chroni reputację skrzynki.")
        aiw_add_need(w, "Za dużo odbitych maili — sprawdź skąd pracownik bierze adresy i skrzynkę, potem uruchom go ponownie",
                     why=f"{bounces} odbić na {sent} maili w 7 dni. Dużo złych adresów = skrzynka ląduje w spamie.",
                     kind="skrzynka", who="czlowiek", blocking=True, source="crm")
        return True
    return False


def aiw_scan_bounces(w):
    """Zwrotki serwerów (mailer-daemon, „Undeliverable”…): adres firmy z listy w treści → etap „zły adres”."""
    key = AIW_BOUNCE_KEY.format(w.id)
    try:
        last = int(get_setting(key) or 0)
    except ValueError:
        last = 0
    rows = (MailMessage.query.filter(MailMessage.folder == "in", MailMessage.id > last,
                                     MailMessage.date >= (w.created_at or datetime.utcnow()))
            .order_by(MailMessage.id).limit(2000).all())
    if not rows:
        return 0
    written = {t.email.lower(): t for t in AiWorkerTarget.query.filter(
        AiWorkerTarget.worker_id == w.id, AiWorkerTarget.last_out_at.isnot(None), AiWorkerTarget.email.isnot(None))}
    found = 0
    for m in rows:
        if not (_AIW_BOUNCE_FROM.match(m.from_addr or "") or _AIW_BOUNCE_SUBJECT.search(m.subject or "")):
            continue
        for addr in {a.lower().strip(".") for a in _AIW_EMAILS.findall(m.body_text or "")}:
            t = written.get(addr)
            if t is not None and t.stage != "zly_adres":
                aiw_set_stage(w, t, "zly_adres", "CRM", "mail wrócił (zwrotka serwera)")
                aiw_log(w, "odbicie", f"{t.company} <{t.email}>: mail wrócił — {m.subject or 'zwrotka serwera'}", t)
                found += 1
    set_setting(key, str(rows[-1].id))
    if found:
        aiw_bounce_guard(w)
    db.session.commit()
    return found


def aiw_due(w, limit=10):
    """Co czeka: odpowiedzi do odpisania, follow-upy, firmy jeszcze nieruszone."""
    rows = AiWorkerTarget.query.filter(AiWorkerTarget.worker_id == w.id,
                                       AiWorkerTarget.stage.notin_(AIW_STOP_STAGES + ("umowa",))).all()
    gap = timedelta(days=max(0, w.days_between or 0))
    now = datetime.utcnow()
    waiting = [t for t in rows if aiw_warm(t)]
    follow = [t for t in rows if not aiw_warm(t) and t.last_out_at and now - t.last_out_at >= gap
              and (t.touches or 0) < max(1, w.max_touches or 1)]
    fresh = [t for t in rows if t.stage == "nowa" and not t.last_out_at and t.email]
    no_mail = [t for t in rows if t.stage == "nowa" and not t.email]
    return {"czekaja_na_odpowiedz": [aiw_target_brief(t) for t in waiting[:limit]],
            "follow_up_mozna": [aiw_target_brief(t) for t in sorted(follow, key=lambda x: x.last_out_at)[:limit]],
            "nowe_do_napisania": [aiw_target_brief(t) for t in fresh[:limit]],
            "bez_adresu": [aiw_target_brief(t) for t in no_mail[:limit]],
            "ile": {"czekaja": len(waiting), "follow_up": len(follow), "nowe": len(fresh), "bez_adresu": len(no_mail)}}


# ---------- artefakty ----------

def aiw_artifact_brief(a):
    size = len(a.data or b"") if a.fmt == "file" else len(a.content or "")
    return {"id": a.id, "tytul": a.title, "rodzaj": a.kind or "", "format": a.fmt, "opis": a.description or "",
            "plik": a.filename or None, "mime": a.mime or None, "rozmiar": size, "wersja": a.version,
            "zlecenie_id": a.brief_id, "zmieniony": to_local(a.updated_at).strftime("%Y-%m-%d %H:%M")}


def aiw_save_artifact(w, inp):
    """Nowy albo zaktualizowany artefakt (tekst / markdown / HTML / CSV / JSON albo plik w base64)."""
    a = None
    if inp.get("artefakt_id"):
        a = db.session.get(AiWorkerArtifact, int(inp["artefakt_id"]))
        if a is None or a.worker_id != w.id:
            return {"error": "nie ma takiego artefaktu (artefakt_id z moje_artefakty)"}
    title = str(inp.get("tytul") or (a.title if a else "")).strip()[:200]
    if not title:
        return {"error": "podaj tytul"}
    raw_b64 = inp.get("plik_base64")
    text = inp.get("tresc")
    if raw_b64:
        try:
            data = _aiw_b64.b64decode(str(raw_b64), validate=True)
        except (ValueError, _aiw_binascii.Error):
            return {"error": "plik_base64: to nie jest poprawny base64"}
        if len(data) > AIW_MAX_ARTIFACT_BYTES:
            return {"error": f"plik za duży (najwyżej {AIW_MAX_ARTIFACT_BYTES // (1024 * 1024)} MB)"}
        mime = str(inp.get("mime") or "application/octet-stream").strip().lower()[:100]
        if not re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", mime):
            return {"error": "mime: np. image/png, application/pdf"}
        fname = re.sub(r"[^\w.\-]+", "_", str(inp.get("nazwa_pliku") or title))[:200]
    elif text is not None:
        text = str(text)
        if len(text) > AIW_MAX_ARTIFACT_TEXT:
            return {"error": f"treść za długa (najwyżej {AIW_MAX_ARTIFACT_TEXT} znaków)"}
    elif a is None:
        return {"error": "podaj tresc (tekst) albo plik_base64"}
    brief_id = inp.get("zlecenie_id")
    if brief_id:
        b = db.session.get(AiWorkerBrief, int(brief_id))
        brief_id = b.id if b is not None and b.worker_id == w.id else None
    new = a is None
    if new:
        a = AiWorkerArtifact(worker_id=w.id, title=title)
        db.session.add(a)
    else:
        a.version = (a.version or 1) + 1
    a.title = title
    if inp.get("rodzaj") is not None or new:
        a.kind = str(inp.get("rodzaj") or "artefakt").strip()[:40]
    if inp.get("opis") is not None:
        a.description = str(inp["opis"]).strip()[:4000] or None
    if brief_id:
        a.brief_id = brief_id
    if raw_b64:
        a.fmt, a.data, a.mime, a.filename, a.content = "file", data, mime, fname, None
    elif text is not None:
        fmt = str(inp.get("format") or "").strip().lower()
        a.fmt = fmt if fmt in AIW_TEXT_FORMATS else "markdown"
        a.content, a.data, a.mime, a.filename = text, None, None, None
    a.updated_at = datetime.utcnow()
    db.session.flush()
    aiw_log(w, "artefakt", f"{'Nowy' if new else 'Zaktualizowany'} artefakt: {a.title} ({a.kind}, wersja {a.version})")
    db.session.commit()
    return {"ok": True, "artefakt": aiw_artifact_brief(a)}


# ---------- narzędzia agenta (konektor /mcp-pracownik/<id>) ----------

def aiw_brief(w):
    """Wszystko, czego agent potrzebuje na start zmiany (narzędzie moje_zadanie)."""
    now = _warsaw_now()
    sender = aiw_sender(w)
    w.last_seen_at = datetime.utcnow()
    aiw_scan_bounces(w)
    problem = aiw_time_problem(w, now)
    sent = aiw_sent_today(w)
    cap = aiw_daily_cap(w)
    approved = aiw_approved_briefs(w)
    active = aiw_active_briefs(w)
    due = aiw_due(w)
    if problem is None and not approved:
        problem = "zlecenie czeka na przygotowanie — szukaj i przygotowuj, nie wysyłaj" if active else "brak zlecenia"
    out = {
        "pracownik": {"id": w.id, "nazwa": w.name, "stanowisko": w.role or "", "status": w.status,
                      "rynek": w.market, "jezyk_maili": AIW_LANGS.get(w.market, "polski")},
        "teraz": f"{now:%Y-%m-%d %H:%M} ({['pon', 'wt', 'śr', 'czw', 'pt', 'sob', 'nd'][now.weekday()]}, czas polski)",
        "mozna_wysylac_teraz": problem is None,
        "dlaczego_nie": problem,
        "podpis": {"imie_nazwisko": sender.get("full_name") or sender["name"], "email": sender.get("email") or "",
                   "telefon": sender.get("phone") or "", "firma": "33Bots",
                   "oferty_pdf_kontakt": aiw_owner(w).get("full_name") or aiw_owner(w)["name"]},
        "zlecenia": [aiw_brief_info(b) for b in active],
        "cele_poza_zleceniami": [aiw_goal_info(g) for g in AiWorkerGoal.query.filter_by(
            worker_id=w.id, brief_id=None, status="aktywny").order_by(AiWorkerGoal.id)],
        "potrzeby": {
            "otwarte": [aiw_need_brief(n) for n in aiw_unique_needs(
                AiWorkerNeed.query.filter_by(worker_id=w.id, status="otwarte").order_by(AiWorkerNeed.id))],
            "zalatwione_ostatnio": [aiw_need_brief(n) for n in AiWorkerNeed.query.filter(
                AiWorkerNeed.worker_id == w.id, AiWorkerNeed.status != "otwarte",
                AiWorkerNeed.resolved_at >= datetime.utcnow() - timedelta(days=7)).order_by(AiWorkerNeed.id)]},
        "zasady_ogolne": w.rules or "",
        "zasady_stale": aiw_fixed_rules(w),
        "limity": {"maile_dziennie_do_firm_bez_odpowiedzi": w.max_per_day, "limit_dzis": cap, "wyslane_dzis": sent,
                   "zostalo_dzis": max(0, cap - sent),
                   "rozgrzewka_skrzynki": bool(aiw_cfg(w).get("rozgrzewka")) and cap < (w.max_per_day or 0),
                   "godziny": f"{w.hour_from}:00–{w.hour_to}:00", "tylko_dni_robocze": bool(w.weekdays_only),
                   "odstep_miedzy_mailami_min": w.min_gap_min, "max_maili_bez_odpowiedzi_do_firmy": w.max_touches,
                   "dni_miedzy_mailami_do_firmy": w.days_between},
        "firmy_wg_etapu": aiw_counts(w),
        "zapas_firm": {"nowe_z_adresem": due["ile"]["nowe"],
                       "na_ile_dni_wysylki": round(due["ile"]["nowe"] / max(1, cap), 1),
                       "uwaga": "Szukaj dalej, gdy zapas spada poniżej kilku dni wysyłki — szukanie nie ma limitu."},
        "do_zrobienia": due,
        "artefakty": [aiw_artifact_brief(a) for a in AiWorkerArtifact.query.filter_by(worker_id=w.id)
                      .order_by(AiWorkerArtifact.updated_at.desc()).limit(30)],
        "ostatnie_wpisy": [{"kiedy": to_local(r.created_at).strftime("%m-%d %H:%M"), "typ": r.kind,
                            "tekst": (r.text or "")[:400]}
                           for r in AiWorkerLog.query.filter_by(worker_id=w.id)
                           .order_by(AiWorkerLog.id.desc()).limit(15).all()],
    }
    if w.status != "pracuje":
        out["STOP"] = "Jesteś wstrzymany. Nic nie wysyłaj i nie zmieniaj — zakończ pracę."
    elif not active:
        out["STOP"] = "Nie masz zatwierdzonego zlecenia. Nic nie rób — zakończ pracę."
    db.session.commit()
    return out


def _aiw_offer_schema():
    tool = next((t for t in ASSISTANT_TOOLS if t["name"] == "prepare_offer"), None)
    return (tool or {}).get("input_schema", {}).get("properties", {}).get("offer")


def aiw_tools():
    firma = {"type": "integer", "description": "id firmy z listy pracownika (lista_firm / moje_zadanie)"}
    tools = [
        {"name": "moje_zadanie",
         "description": "START KAŻDEJ ZMIANY. Zatwierdzone zlecenia (cele z postępem, zadania, umiejętności, zasady, "
                        "ryzyka, pomysły, artefakty do prowadzenia), zasady stałe, limity i ile maili zostało dziś, czy "
                        "teraz wolno wysyłać, podpis, firmy wg etapu, co czeka, Twoje artefakty i ostatnie wpisy.",
         "input_schema": {"type": "object", "properties": {}, "required": []}},
        {"name": "lista_firm",
         "description": "Firmy z Twojej listy (domyślnie wszystkie poza odmową i nie kontaktować). Filtr po etapie "
                        "albo po fragmencie nazwy / adresu.",
         "input_schema": {"type": "object", "properties": {
             "etap": {"type": "string", "enum": [k for k, _ in AIW_STAGES]},
             "szukaj": {"type": "string"}, "strona": {"type": "integer", "description": "po 50, od 1"}},
             "required": []}},
        {"name": "dodaj_firmy",
         "description": "Dodaje firmy do Twojej listy (np. znalezione w internecie) — do 200 naraz, wywołuj ile trzeba "
                        "(lista nie ma limitu). Tylko prawdziwe dane ze źródła — nie zgaduj adresów e-mail (zły adres "
                        "= odbicie i spam). Duplikaty i adresy z listy „nie kontaktować” CRM pominie / oznaczy.",
         "input_schema": {"type": "object", "properties": {
             "firmy": {"type": "array", "maxItems": AIW_MAX_TARGETS_PER_CALL, "items": {"type": "object", "properties": {
                 "firma": {"type": "string"}, "email": {"type": "string"}, "osoba": {"type": "string"},
                 "telefon": {"type": "string"}, "www": {"type": "string"},
                 "notatki": {"type": "string", "description": "skąd ta firma, dlaczego pasuje"},
                 "cel_id": {"type": "integer"}}, "required": ["firma"]}}},
             "required": ["firmy"]}},
        {"name": "zmien_firme",
         "description": "Zmienia firmę: etap (zainteresowana / oferta / umowa zakłada leada w CRM, odmowa, "
                        "nie_kontaktowac), dopisuje notatkę, poprawia dane kontaktu.",
         "input_schema": {"type": "object", "properties": {
             "firma_id": firma, "etap": {"type": "string", "enum": [k for k, _ in AIW_STAGES]},
             "notatka": {"type": "string", "description": "dopisywana na końcu notatek firmy"},
             "email": {"type": "string"}, "osoba": {"type": "string"}, "telefon": {"type": "string"},
             "cel_id": {"type": "integer"}}, "required": ["firma_id"]}},
        {"name": "nowe_odpowiedzi",
         "description": "Odpowiedzi firm z Twojej listy, które przyszły od ostatniego sprawdzenia (pełna treść). "
                        "Oznacza je jako przeczytane (etap odpowiedź; „NIE” → nie kontaktować). dni=N: wszystkie "
                        "z ostatnich N dni (nic nie zmienia).",
         "input_schema": {"type": "object", "properties": {"dni": {"type": "integer"}}, "required": []}},
        {"name": "wyslij_mail",
         "description": "Wysyła PRAWDZIWEGO maila do firmy z Twojej listy (ze skrzynki i z podpisem nadawcy). Najpierw "
                        "CRM sprawdza limity, potem weryfikator czyta maila — przy odmowie nic nie wychodzi, a Ty "
                        "dostajesz uwagi do poprawki. Odpowiadając klientowi podaj odpowiedz_na (mail_id z "
                        "nowe_odpowiedzi), żeby mail poszedł w tym samym wątku.",
         "input_schema": {"type": "object", "properties": {
             "firma_id": firma, "temat": {"type": "string"},
             "tresc": {"type": "string", "description": "zwykły tekst z podpisem nadawcy"},
             "odpowiedz_na": {"type": "integer", "description": "mail_id z nowe_odpowiedzi"}},
             "required": ["firma_id", "temat", "tresc"]}},
        {"name": "zglos_potrzebe",
         "description": "Zgłoś wąskie gardło albo potrzebę — ludzie zobaczą to w CRM i odpowiedzą (odpowiedź wróci w "
                        "moje_zadanie → potrzeby). Np. osobna skrzynka do outreachu, dostęp do bazy / katalogu, "
                        "konektor, decyzja handlowa (rabat, warunki), dane. Konkretnie: co, dlaczego, co zyskamy.",
         "input_schema": {"type": "object", "properties": {
             "co": {"type": "string"}, "dlaczego": {"type": "string"},
             "rodzaj": {"type": "string", "enum": list(AIW_NEED_KINDS)},
             "blokuje": {"type": "boolean", "description": "true = bez tego nie posunę zlecenia dalej"},
             "zlecenie_id": {"type": "integer"}}, "required": ["co", "dlaczego"]}},
        {"name": "zapisz_wpis",
         "description": "Wpis do Twojego dziennika w CRM: raport (koniec zmiany: co zrobione, liczby, wnioski, plan), "
                        "eksperyment (hipoteza → jak sprawdzasz → wynik i wniosek), notatka albo linkedin (gotowa "
                        "wiadomość na LinkedIn: do kogo + treść — wyśle człowiek).",
         "input_schema": {"type": "object", "properties": {
             "typ": {"type": "string", "enum": list(AIW_AGENT_KINDS)}, "tekst": {"type": "string"},
             "firma_id": {"type": "integer", "description": "opcjonalnie: której firmy dotyczy"}},
             "required": ["typ", "tekst"]}},
        {"name": "zapisz_postep",
         "description": "Postęp celu, którego nie liczy CRM (pole liczy w celu = „Ty: zapisz_postep”): ile już zrobione "
                        "i krótki komentarz (na czym to opierasz). Cele liczone z listy firm zmieniasz etapami firm.",
         "input_schema": {"type": "object", "properties": {
             "cel_id": {"type": "integer"}, "zrobione": {"type": "integer"}, "komentarz": {"type": "string"}},
             "required": ["cel_id", "zrobione"]}},
        {"name": "zapisz_artefakt",
         "description": "Tworzy albo aktualizuje (artefakt_id) artefakt w CRM — dowolny: raport, tabela, analiza, plan, "
                        "baza wiedzy, strona HTML (np. z wykresem), grafika, plik. Tekst: tresc + format (markdown, "
                        "html, csv, json, text). Plik (np. PNG wygenerowany w sandboxie, PDF): plik_base64 + mime + "
                        "nazwa_pliku (do 5 MB). Ludzie widzą artefakty na karcie pracownika.",
         "input_schema": {"type": "object", "properties": {
             "artefakt_id": {"type": "integer", "description": "podaj, żeby zaktualizować istniejący (nowa wersja)"},
             "tytul": {"type": "string"}, "rodzaj": {"type": "string", "description": "dowolna etykieta"},
             "opis": {"type": "string"}, "zlecenie_id": {"type": "integer"},
             "tresc": {"type": "string"}, "format": {"type": "string", "enum": list(AIW_TEXT_FORMATS)},
             "plik_base64": {"type": "string"}, "mime": {"type": "string"}, "nazwa_pliku": {"type": "string"}},
             "required": ["tytul"]}},
        {"name": "moje_artefakty",
         "description": "Lista Twoich artefaktów (bez treści).",
         "input_schema": {"type": "object", "properties": {}, "required": []}},
        {"name": "pobierz_artefakt",
         "description": "Treść jednego artefaktu (tekst; plik do 1 MB jako base64).",
         "input_schema": {"type": "object", "properties": {"artefakt_id": {"type": "integer"}},
                          "required": ["artefakt_id"]}},
    ]
    names = {t["name"] for t in ASSISTANT_TOOLS}
    if "quote_price" in names:
        quote = next(t for t in ASSISTANT_TOOLS if t["name"] == "quote_price")
        tools.append({"name": "wycena", "description": "Kalkulator wyceny CRM (jedyne źródło cen; weryfikator widzi "
                                                       "Twoje wyceny). " + quote["description"],
                      "input_schema": quote["input_schema"]})
    offer_schema = _aiw_offer_schema()
    if offer_schema and "prepare_offer" in names:
        tools.append({"name": "wyslij_oferte",
                      "description": "Oferta PDF w firmowym layoucie 33Bots wysłana do firmy z listy (mail + PDF) po "
                                     "sprawdzeniu przez weryfikatora. Zakłada leada w CRM, firma przechodzi na etap "
                                     "oferta. Cena tylko z wyceny. Te same limity co wyslij_mail.",
                      "input_schema": {"type": "object", "properties": {
                          "firma_id": firma, "temat": {"type": "string"},
                          "tresc": {"type": "string", "description": "treść maila z podpisem"},
                          "wartosc": {"type": "number", "description": "wartość netto do leada"},
                          "oferta": offer_schema}, "required": ["firma_id", "temat", "tresc", "oferta"]}})
    return tools


def _aiw_target(w, inp):
    try:
        tid = int(inp.get("firma_id") or 0)
    except (TypeError, ValueError):
        tid = 0
    t = db.session.get(AiWorkerTarget, tid) if tid else None
    return t if t is not None and t.worker_id == w.id else None


def aiw_tool(w, name, inp):
    """Wykonuje narzędzie agenta-pracownika. Zwraca dict (zamieniany na JSON)."""
    if name == "moje_zadanie":
        return aiw_brief(w)
    if name == "lista_firm":
        q = AiWorkerTarget.query.filter(AiWorkerTarget.worker_id == w.id)
        if inp.get("etap") in AIW_STAGE_LABELS:
            q = q.filter(AiWorkerTarget.stage == inp["etap"])
        else:
            q = q.filter(AiWorkerTarget.stage.notin_(AIW_STOP_STAGES))
        s = str(inp.get("szukaj") or "").strip()
        if s:
            like = f"%{s}%"
            q = q.filter(db.or_(AiWorkerTarget.company.ilike(like), AiWorkerTarget.email.ilike(like),
                                AiWorkerTarget.contact_name.ilike(like)))
        page = max(1, int(inp.get("strona") or 1))
        total = q.count()
        rows = q.order_by(AiWorkerTarget.id).offset((page - 1) * 50).limit(50).all()
        return {"razem": total, "strona": page, "firmy": [aiw_target_brief(t) for t in rows]}
    if name == "nowe_odpowiedzi":
        return {"odpowiedzi": aiw_new_replies(w, inp.get("dni"))}
    if name == "moje_artefakty":
        return {"artefakty": [aiw_artifact_brief(a) for a in AiWorkerArtifact.query.filter_by(worker_id=w.id)
                              .order_by(AiWorkerArtifact.updated_at.desc()).all()]}
    if name == "pobierz_artefakt":
        a = db.session.get(AiWorkerArtifact, int(inp.get("artefakt_id") or 0))
        if a is None or a.worker_id != w.id:
            return {"error": "nie ma takiego artefaktu"}
        out = aiw_artifact_brief(a)
        if a.fmt == "file":
            if len(a.data or b"") <= 1024 * 1024:
                out["plik_base64"] = _aiw_b64.b64encode(a.data or b"").decode()
        else:
            out["tresc"] = a.content or ""
        return out
    if name == "zapisz_wpis":
        kind = inp.get("typ") if inp.get("typ") in AIW_AGENT_KINDS else "notatka"
        text = str(inp.get("tekst") or "").strip()
        if not text:
            return {"error": "pusty wpis"}
        aiw_log(w, kind, text, _aiw_target(w, inp))
        db.session.commit()
        return {"ok": True}
    if w.status != "pracuje":  # wszystko poniżej zmienia dane albo wysyła — tylko w pracy
        return {"error": "Pracownik jest wstrzymany — nic nie zmieniaj i nie wysyłaj, zakończ pracę."}
    if name == "zapisz_artefakt":
        return aiw_save_artifact(w, inp)
    if name == "zglos_potrzebe":
        bid = inp.get("zlecenie_id")
        b = db.session.get(AiWorkerBrief, int(bid)) if bid else None
        n = aiw_add_need(w, inp.get("co"), inp.get("dlaczego"), kind=inp.get("rodzaj") or "inne", who="czlowiek",
                         blocking=bool(inp.get("blokuje")), source="agent",
                         brief_id=b.id if b is not None and b.worker_id == w.id else None)
        if n is None:
            return {"error": "napisz, czego potrzebujesz (co)"}
        db.session.commit()
        return {"ok": True, "potrzeba": aiw_need_brief(n),
                "dalej": "Rób resztę pracy — odpowiedź zobaczysz w moje_zadanie → potrzeby."}
    if name == "zapisz_postep":
        g = db.session.get(AiWorkerGoal, int(inp.get("cel_id") or 0))
        if g is None or g.worker_id != w.id:
            return {"error": "nie ma takiego celu"}
        if g.success_stage in AIW_PROGRESS:
            return {"error": "ten cel liczy CRM z listy firm — zmieniaj etapy firm (zmien_firme)"}
        g.progress = max(0, int(inp.get("zrobione") or 0))
        g.note = str(inp.get("komentarz") or "").strip()[:2000] or g.note
        aiw_log(w, "postep", f"{g.title}: {g.progress}/{g.target_count}" + (f" — {g.note}" if g.note else ""))
        aiw_check_goals(w)
        db.session.commit()
        return {"ok": True, "cel": aiw_goal_info(g)}
    if name == "dodaj_firmy":
        rows = [r for r in (inp.get("firmy") or []) if isinstance(r, dict)][:AIW_MAX_TARGETS_PER_CALL]
        added, skipped = aiw_add_targets(w, rows, who="agent")
        db.session.commit()
        return {"dodane": [aiw_target_brief(t) for t in added], "pominiete": skipped}
    if name == "wycena":
        res = aiw_json(_assistant_execute("quote_price", dict(inp), aiw_owner(w))[0], {})
        if not res.get("error"):
            aiw_log(w, "wycena", f"Wycena {json.dumps(inp, ensure_ascii=False)[:300]}:\n"
                                 f"{json.dumps(res, ensure_ascii=False)[:1500]}")
            db.session.commit()
        return res
    t = _aiw_target(w, inp)
    if t is None:
        return {"error": "nie ma takiej firmy na Twojej liście (firma_id z lista_firm / moje_zadanie)"}
    if name == "zmien_firme":
        if inp.get("email") is not None:
            email = _aiw_clean_email(inp["email"])
            if not email:
                return {"error": "niepoprawny e-mail"}
            t.email = email
        for key, attr in (("osoba", "contact_name"), ("telefon", "phone")):
            if inp.get(key) is not None:
                setattr(t, attr, str(inp[key]).strip()[:200] or None)
        if inp.get("cel_id"):
            g = db.session.get(AiWorkerGoal, int(inp["cel_id"]))
            if g is not None and g.worker_id == w.id:
                t.goal_id = g.id
        note = str(inp.get("notatka") or "").strip()
        if note:
            t.notes = ((t.notes or "") + f"\n[{to_local(datetime.utcnow()):%d.%m}] {note}").strip()[-8000:]
        stage = inp.get("etap")
        lead_err = None
        if stage in AIW_STAGE_LABELS:
            if stage in ("zainteresowana", "oferta", "umowa"):
                _lead, lead_err = aiw_make_lead(w, t)
            aiw_set_stage(w, t, stage, "agent", note or None)
        t.updated_at = datetime.utcnow()
        db.session.commit()
        out = {"ok": True, "firma": aiw_target_brief(t)}
        if lead_err:
            out["uwaga"] = f"Lead w CRM nie powstał: {lead_err}"
        return out
    if name == "wyslij_mail":
        return aiw_send_mail(w, t, inp.get("temat"), inp.get("tresc"), inp.get("odpowiedz_na"))
    if name == "wyslij_oferte":
        return aiw_send_offer(w, t, {"subject": inp.get("temat"), "body": inp.get("tresc"),
                                     "value": inp.get("wartosc"), "offer": inp.get("oferta")})
    return {"error": f"nieznane narzędzie {name}"}


AIW_TOKEN_KEY = "ai_worker_token:{}"


def aiw_token(w, renew=False):
    """Własny klucz konektora pracownika (w ustawieniach CRM). Działa TYLKO na /mcp-pracownik/<jego id> — nie otwiera
    innych pracowników ani zwykłego konektora /mcp/<osoba> (tam jest MCP_SECRET), więc agent nie obejdzie limitów."""
    key = AIW_TOKEN_KEY.format(w.id)
    token = None if renew else get_setting(key)
    if not token:
        token = "aiw_" + secrets.token_urlsafe(32)
        set_setting(key, token)
        db.session.commit()
    return token


@app.route("/mcp-pracownik/<int:wid>", methods=["POST", "GET", "DELETE"])
def mcp_ai_worker(wid):
    """Konektor MCP jednego pracownika AI — tylko jego narzędzia, tylko z jego własnym kluczem (nagłówek Bearer)."""
    w = db.session.get(AiWorker, wid)
    given = _mcp_header_secret()
    stored = get_setting(AIW_TOKEN_KEY.format(wid)) if w is not None else None
    if w is None or not stored or not _mcp_secret_ok(given, stored):
        return jsonify({"error": "Brak albo zły klucz pracownika — wyślij nagłówek Authorization: Bearer <klucz z karty "
                                 "pracownika w CRM>"}), 401
    if request.method != "POST":
        return "", 405
    payload = request.get_json(silent=True)
    if payload is None:
        abort(400)

    def handle(req):
        method, rid, params = req.get("method"), req.get("id"), req.get("params") or {}
        if rid is None:
            return None
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": params.get("protocolVersion") or _MCP_PROTOCOL_FALLBACK,
                "capabilities": {"tools": {}}, "serverInfo": {"name": f"33bots-pracownik-{w.id}", "version": "1.0.0"}}}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": rid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": rid, "result": {"tools": [
                {"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]}
                for t in aiw_tools()]}}
        if method == "tools/call":
            name, args = str(params.get("name") or ""), params.get("arguments") or {}
            try:
                out = aiw_tool(w, name, dict(args))
                is_error = bool(isinstance(out, dict) and out.get("error"))
                text = json.dumps(out, ensure_ascii=False, default=str)
            except Exception as e:
                db.session.rollback()
                app.logger.exception("mcp_ai_worker %s", name)
                text, is_error = json.dumps({"error": f"wyjątek: {type(e).__name__}"}), True
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}],
                                                             "isError": is_error}}
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"nieznana metoda: {method}"}}

    if isinstance(payload, list):
        replies = [r for r in (handle(x) for x in payload if isinstance(x, dict)) if r]
        return (jsonify(replies), 200) if replies else ("", 202)
    reply = handle(payload)
    return ("", 202) if reply is None else jsonify(reply)


# ---------- przegląd dla ludzi (lista, narzędzie ai_workers w zwykłym konektorze) ----------

def aiw_working_count():
    try:
        return AiWorker.query.filter_by(status="pracuje").count()
    except Exception:
        db.session.rollback()
        return 0


def aiw_waiting_count():
    """Ile rzeczy czeka na ludzi: otwarte potrzeby, pytania Claude'a, plany do zatwierdzenia, LinkedIn do wysłania."""
    return (AiWorkerNeed.query.filter_by(status="otwarte").count()
            + AiWorkerBrief.query.filter(AiWorkerBrief.status.in_(("pytania", "gotowe"))).count()
            + AiWorkerLog.query.filter_by(kind="linkedin", done=False).count())


def aiw_nav_badge():
    """Licznik w menu: co czeka na ludzi (żółty) albo — gdy nic — ilu pracowników pracuje (zielony)."""
    try:
        waiting = aiw_waiting_count()
    except Exception:
        db.session.rollback()
        waiting = 0
    if waiting:
        return {"count": waiting, "color": "var(--yellow)",
                "hint": "Pracownicy AI czekają na Was: potrzeby, pytania, plany do zatwierdzenia, LinkedIn"}
    return {"count": aiw_working_count(), "color": "var(--green)", "hint": "Pracownicy AI w pracy"}


app.jinja_env.globals.update(aiw_working_count=aiw_working_count, aiw_nav_badge=aiw_nav_badge)


def aiw_summary(w, log_rows=8):
    sender = aiw_sender(w)
    return {"id": w.id, "nazwa": w.name, "status": w.status, "stanowisko": w.role or "", "nadawca": sender["name"],
            "zlecenia": [aiw_brief_info(b, full=False) for b in AiWorkerBrief.query.filter_by(worker_id=w.id)
                         .order_by(AiWorkerBrief.id)],
            "cele": [aiw_goal_info(g) for g in AiWorkerGoal.query.filter_by(worker_id=w.id).order_by(AiWorkerGoal.id)],
            "firmy_wg_etapu": aiw_counts(w), "wyslane_dzis": aiw_sent_today(w, cold_only=False),
            "limit_dzienny": w.max_per_day,
            "korekty_dzis": AiWorkerLog.query.filter(AiWorkerLog.worker_id == w.id, AiWorkerLog.kind == "korekta",
                                                     AiWorkerLog.created_at >= _aiw_day_start_utc()).count(),
            "artefakty": AiWorkerArtifact.query.filter_by(worker_id=w.id).count(),
            "potrzeby_otwarte": [aiw_need_brief(n) for n in AiWorkerNeed.query.filter_by(worker_id=w.id, status="otwarte")
                                 .order_by(AiWorkerNeed.id)],
            "agent_ostatnio": to_local(w.last_seen_at).strftime("%Y-%m-%d %H:%M") if w.last_seen_at else None,
            "ostatnie_wpisy": [{"kiedy": to_local(r.created_at).strftime("%Y-%m-%d %H:%M"), "typ": r.kind,
                                "tekst": (r.text or "")[:600]}
                               for r in AiWorkerLog.query.filter_by(worker_id=w.id)
                               .order_by(AiWorkerLog.id.desc()).limit(log_rows).all()]}


def aiw_checker_stats(days=7):
    """Weryfikator: ile wiadomości przepuścił, ile odesłał do poprawki (wszyscy pracownicy)."""
    since = datetime.utcnow() - timedelta(days=days)
    q = AiWorkerLog.query.filter(AiWorkerLog.created_at >= since)
    return {"przepuszczone": q.filter(AiWorkerLog.kind.in_(("mail_out", "oferta"))).count(),
            "do_poprawki": q.filter(AiWorkerLog.kind == "korekta").count(),
            "ostatnie_korekty": AiWorkerLog.query.filter_by(kind="korekta").order_by(AiWorkerLog.id.desc()).limit(5).all()}


def ai_workers_tool(inp, user):
    """Narzędzie ai_workers w zwykłym konektorze: jak idzie pracownikom AI (tylko odczyt)."""
    wid = inp.get("worker_id")
    if wid:
        w = db.session.get(AiWorker, int(wid))
        if w is None:
            return {"error": "nie ma takiego pracownika"}
        out = aiw_summary(w, log_rows=40)
        out["zlecenia"] = [aiw_brief_info(b) for b in AiWorkerBrief.query.filter_by(worker_id=w.id).order_by(AiWorkerBrief.id)]
        out["raporty"] = [{"kiedy": to_local(r.created_at).strftime("%Y-%m-%d %H:%M"), "tekst": r.text}
                          for r in AiWorkerLog.query.filter_by(worker_id=w.id, kind="raport")
                          .order_by(AiWorkerLog.id.desc()).limit(10).all()]
        out["artefakty_lista"] = [aiw_artifact_brief(a) for a in AiWorkerArtifact.query.filter_by(worker_id=w.id)]
        return out
    st = aiw_checker_stats()
    return {"pracownicy": [aiw_summary(w) for w in AiWorker.query.order_by(AiWorker.id).all()],
            "weryfikator_7_dni": {"przepuszczone": st["przepuszczone"], "do_poprawki": st["do_poprawki"]}}


def aiw_seed_once(user):
    """Pierwsze wejście w CRM PL: Pracownik 1 ze szkicem zlecenia (agencje, umowa ramowa) — do opracowania z Claude'em."""
    if get_setting(AIW_SEED_KEY):  # raz na zawsze — usunięty / przemianowany pracownik już nie wraca
        return
    set_setting(AIW_SEED_KEY, "1")
    if "pl" in markets.MARKETS:
        w = AiWorker(name="Pracownik 1", market="pl", sender_id=user["id"], created_by=user["id"],
                     role="Outreach do agencji eventowych i marketingowych w Polsce.",
                     rules="Ton: jak człowiek z zespołu, krótko i konkretnie, bez nachalnej sprzedaży.")
        db.session.add(w)
        db.session.flush()
        db.session.add(AiWorkerBrief(
            worker_id=w.id, created_by=user["id"], title="Agencje: stała współpraca i umowa ramowa",
            idea="Napisz do 50 agencji i zrób 10 agencji, które będą zainteresowane pakietem stałej oferty i podpisaniem "
                 "umowy ramowej na wynajem robotów humanoidalnych. Pracujesz około 2 tygodni: wysyłasz maile, "
                 "przygotowujesz oferty, odpisujesz, zbijasz obiekcje, wymyślasz kreatywne sposoby dotarcia."))
        aiw_log(w, "system", "Utworzony — wstrzymany do pilotażu (styczeń). Szkic zlecenia czeka na opracowanie.")
    db.session.commit()
