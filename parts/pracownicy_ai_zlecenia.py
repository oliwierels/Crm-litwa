# Część crm.py — wspólna dla CRM PL i CRM LT/DE (ten sam plik w obu repozytoriach; zmiana tutaj = zmiana w obu).
# Wczytywana przez _include("pracownicy_ai_zlecenia") zaraz po parts/pracownicy_ai.py — działa w przestrzeni nazw crm.py.
# Temat: PRACOWNICY AI — zlecenia opracowywane z Claude'em i widoki dla ludzi (zakładka „Pracownicy AI”).
#
# Zlecenie, krok po kroku:
# 1) człowiek opisuje albo dyktuje pomysł (szkic) — bez szablonu i bez narzuconego procesu,
# 2) „✨ Opracuj z Claude'em”: Claude pisze, jak to rozumie, i zadaje pytania doprecyzowujące (w pierwszej rundzie
#    zawsze, chyba że opis jest kompletny); człowiek odpowiada — do 3 rund — albo prosi o plan od razu,
# 3) Claude robi plan: cel główny, mierzalne cele, zadania z umiejętnościami (skill: jak robić to dobrze) i zasadami do
#    każdego zadania, zasady całego zlecenia, ryzyka i jak je ograniczamy, pomysły do przetestowania, artefakty,
# 4) człowiek poprawia plan uwagami (Claude przerabia) albo zatwierdza — dopiero wtedy pracownik dostaje zlecenie
#    (moje_zadanie), a jego cele trafiają na kartę pracownika.
# Opracowanie idzie w tle (_start_job), strona odświeża się sama. Nic tu nie wysyła maili.
import csv as _aiw_csv
import io as _aiw_io

AIW_BRIEF_MAX_ROUNDS = 3
AIW_BRIEF_STALE = timedelta(minutes=10)  # „Claude opracowuje…” dłużej = coś przerwało pracę w tle

AIW_BRIEF_TOOL = {
    "name": "opracuj_zlecenie",
    "description": "Opracowanie zlecenia dla pracownika AI: jak rozumiesz pomysł, pytania doprecyzowujące albo pełny plan.",
    "input_schema": {"type": "object", "properties": {
        "tytul": {"type": "string", "description": "Krótki tytuł zlecenia (do 80 znaków)"},
        "jak_rozumiem": {"type": "string", "description": "Twoimi słowami: co pracownik ma osiągnąć, dla kogo, po co, "
                                                          "co jest sukcesem i czego nie robić (4–10 zdań)"},
        "pytania": {"type": "array", "items": {"type": "string"},
                    "description": "Pytania doprecyzowujące — konkretne, każde o jednej rzeczy. Puste = wszystko "
                                   "jasne i pełny plan jest w polu plan."},
        "plan": {"type": "object", "description": "Pełny plan — tylko gdy pytania są puste", "properties": {
            "cel_glowny": {"type": "string"},
            "cele": {"type": "array", "items": {"type": "object", "properties": {
                "tytul": {"type": "string"}, "ile": {"type": "integer"},
                "jak_mierzyc": {"type": "string"},
                "etap_firmy": {"type": "string", "enum": ["", "napisano", "odpowiedz", "zainteresowana", "oferta", "umowa"],
                               "description": "Gdy cel liczą firmy z listy pracownika: etap sukcesu. Puste = postęp "
                                              "zgłasza pracownik."},
                "termin": {"type": "string", "description": "YYYY-MM-DD albo puste"}},
                "required": ["tytul", "ile", "jak_mierzyc"]}},
            "zadania": {"type": "array", "items": {"type": "object", "properties": {
                "tytul": {"type": "string"}, "opis": {"type": "string"},
                "umiejetnosci": {"type": "string", "description": "Skill: jak robić to dobrze — konkretne wskazówki, "
                                                                 "przykłady, kryteria jakości, typowe błędy"},
                "zasady": {"type": "array", "items": {"type": "string"}},
                "rezultat": {"type": "string", "description": "co ma powstać (wynik, artefakt)"}},
                "required": ["tytul", "opis", "umiejetnosci", "zasady"]}},
            "zasady": {"type": "array", "items": {"type": "string"}, "description": "zasady całego zlecenia"},
            "ryzyka": {"type": "array", "items": {"type": "object", "properties": {
                "ryzyko": {"type": "string"}, "jak_ograniczamy": {"type": "string"}}}},
            "pomysly": {"type": "array", "items": {"type": "string"}, "description": "kreatywne podejścia do przetestowania"},
            "artefakty": {"type": "array", "items": {"type": "string"},
                          "description": "artefakty, które pracownik ma prowadzić w CRM (raporty, tabele, grafiki…)"},
            "raportowanie": {"type": "string", "description": "co i jak często pracownik raportuje"},
            "zakres": {"type": "string", "description": "Jak duży jest cały zakres (np. ok. 3000 agencji eventowych "
                                                       "w Polsce), skąd to szacujesz i jak go wyczerpać — „wszystkie” "
                                                       "znaczy wszystkie, nie pierwsze wyniki"},
            "zrodla": {"type": "array", "items": {"type": "string"},
                       "description": "gdzie szukać (katalogi, mapy, rejestry, portale branżowe, targi, LinkedIn…)"},
            "segment_kreatywny": {"type": "object", "properties": {
                "udzial": {"type": "string", "description": "ile czasu / wysiłku na eksperymenty, np. 20%"},
                "eksperymenty": {"type": "array", "items": {"type": "object", "properties": {
                    "hipoteza": {"type": "string"}, "jak_sprawdzic": {"type": "string"}, "miara": {"type": "string"}},
                    "required": ["hipoteza", "jak_sprawdzic", "miara"]}}}},
            "waskie_gardla": {"type": "array", "items": {"type": "object", "properties": {
                "waskie_gardlo": {"type": "string"}, "rozwiazanie": {"type": "string"}}}},
            "przygotowanie": {"type": "array", "description": "Co przygotować, żeby pracownik nie utknął: dostępy, "
                                                              "konektory, skrzynka, dane, decyzje, limity",
                              "items": {"type": "object", "properties": {
                                  "co": {"type": "string"}, "dlaczego": {"type": "string"},
                                  "rodzaj": {"type": "string", "enum": list(AIW_NEED_KINDS)},
                                  "kto": {"type": "string", "enum": list(AIW_NEED_WHO)},
                                  "blokuje": {"type": "boolean", "description": "true = bez tego pracownik nie może "
                                                                                "wysyłać (start czeka)"}},
                                  "required": ["co", "dlaczego", "rodzaj", "kto", "blokuje"]}}}}},
        "required": ["tytul", "jak_rozumiem", "pytania"]},
}


def _aiw_brief_system(w):
    limits = (f"maile tylko {'w dni robocze, ' if w.weekdays_only else ''}{w.hour_from}:00–{w.hour_to}:00, najwyżej "
              f"{w.max_per_day} dziennie do firm, które jeszcze nie odpisały, odstęp {w.min_gap_min} min, najwyżej "
              f"{w.max_touches} maili bez odpowiedzi do jednej firmy, co {w.days_between} dni")
    return (
        "Jesteś kierownikiem, który przygotowuje zlecenie dla autonomicznego pracownika AI firmy 33Bots (wynajem "
        "i sprzedaż robotów humanoidalnych Unitree G1; rynki: Polska, Litwa, Niemcy). Człowiek opisał albo podyktował "
        "pomysł. Twoje zadanie: zrozumieć go, doprecyzować i zamienić w jasne zlecenie, które pracownik wykona sam, bez "
        "nadzoru krok po kroku — i bez ryzyka dla firmy.\n"
        "Pracownik umie: szukać w internecie; pisać i odpisywać mailem (każdy mail przed wysyłką czyta weryfikator, "
        f"limity pilnuje CRM: {limits}); prowadzić listę firm z etapami (nowa → napisano → odpowiedź → zainteresowana "
        "→ oferta → umowa, albo odmowa / nie kontaktować); wyceniać z kalkulatora CRM i wysyłać oferty PDF; zakładać "
        "leady w CRM dla zainteresowanych firm; tworzyć w CRM dowolne artefakty (raporty, tabele, analizy, strony "
        "HTML, grafiki z kodu); przygotowywać wiadomości na LinkedIn (wysyła człowiek). Nie umie: dzwonić, wysyłać na "
        "LinkedInie, podpisywać umów, rezerwować robotów, płacić.\n"
        "Zasady stałe (obowiązują zawsze):\n" + "\n".join(f"- {r}" for r in aiw_fixed_rules(w)) + "\n"
        "Nie ma jednego procesu: zadania, umiejętności i zasady dopasuj do TEGO zlecenia. Zostaw pracownikowi swobodę "
        "i zachęć go do kreatywności (pomysły do przetestowania), ale granice — czego nie wolno, co wymaga człowieka — "
        "mają być jasne.\n"
        "Pytania: w pierwszej rundzie zadaj 3–8 konkretnych pytań o to, czego nie wiesz, a co zmienia pracę (np. co "
        "dokładnie oferujemy, warunki i rabaty, grupa docelowa, region, ton, co jest sukcesem, termin, czego unikać), "
        "chyba że opis jest naprawdę kompletny. W kolejnych rundach pytaj tylko o to, co nadal blokuje dobry plan. Gdy "
        "masz dość informacji albo polecenie mówi o planie — pytania puste i pełny plan. Nie wymyślaj warunków "
        "handlowych: czego nie wiesz, zapisz jako zasadę ostrożności („nie podawaj X, zapytaj zespół”).\n"
        "ZAKRES: gdy cel mówi o całym rynku („wszystkie agencje eventowe w Polsce”), zakres to cały rynek — oszacuj "
        "jego wielkość, wypisz źródła i zaplanuj ciągłe szukanie w tle, równolegle z wysyłką (wysyłkę ogranicza "
        "dostarczalność, szukania nic). Nigdy nie zakładaj, że pierwsza lista to komplet.\n"
        "SEGMENT KREATYWNY: zaplanuj eksperymenty (hipoteza, jak sprawdzić, miara) i ile czasu na nie — pracownik ma "
        "szukać lepszych sposobów, nie tylko powtarzać jeden.\n"
        "WĄSKIE GARDŁA I PRZYGOTOWANIE: wypisz, co może pracownika zablokować albo spowolnić (skrzynka i jej reputacja "
        "przy dużym wolumenie, limity wysyłki, zły adres = odbicia, brak danych, dostęp do źródeł i konektorów, decyzje "
        "handlowe) i co trzeba przygotować PRZED startem — konkretnie, kto to robi (człowiek / CRM / pracownik) i czy "
        "blokuje wysyłkę. Uwzględnij STAN CRM z wiadomości (skrzynka, dostarczalność domeny, limity). Przy dużym "
        "wolumenie zimnych maili zalecaj osobną skrzynkę (najlepiej osobną domenę) do outreachu z rozgrzewką, "
        "SPF/DKIM/DMARC i weryfikację adresów przed wysyłką.\n"
        "Cele mierzalne (liczba + jak mierzyć). Ryzyka z konkretnym sposobem ograniczenia. Pisz po polsku, konkretnie.")


def aiw_setup_facts(w, dns=True):
    """Stan CRM dla opracowania zlecenia: skrzynka, rozgrzewka, limity, dostarczalność domeny nadawcy (DNS — w tle)."""
    sender = aiw_sender(w)
    cfg = aiw_cfg(w)
    login, _pwd = _mailbox_for(sender) if not aiw_own_mailbox_problem(w) else (None, None)
    lines = [f"Nadawca maili: {sender.get('full_name') or sender['name']} <{sender.get('email') or '?'}>"
             + (" — WŁASNA skrzynka pracownika" if cfg.get("skrzynka") else " — skrzynka osoby z zespołu (wspólna reputacja)"),
             f"Hasło SMTP skrzynki w Railway: {'jest' if login else 'BRAK'}",
             f"Limity: {w.max_per_day} zimnych maili dziennie, {w.hour_from}–{w.hour_to}, odstęp {w.min_gap_min} min; "
             f"rozgrzewka: {'tak, od ' + str(cfg.get('start')) + ' +' + str(cfg.get('krok')) + '/dzień' if cfg.get('rozgrzewka') else 'nie'}"]
    for n in aiw_crm_needs(w):
        lines.append(f"Brak w CRM: {n['co']} ({n['dlaczego']})")
    if dns:
        domain = (sender.get("email") or login or "").split("@")[-1].lower()
        try:
            rows = [r for r in deliverability_report() if r["domain"] == domain] if domain else []
        except Exception:
            rows = []
        for r in rows:
            lines.append(f"Dostarczalność {domain}: SPF {'ok' if r['spf'] else 'BRAK'}, DKIM {'ok' if r['dkim'] else 'brak'}, "
                         f"DMARC {'ok' if r['dmarc'] else 'BRAK'}" + (" — " + " ".join(r["tips"]) if r["tips"] else ""))
        if domain and not rows:
            lines.append(f"Dostarczalność {domain}: CRM nie sprawdza tej domeny (sprawdź SPF/DKIM/DMARC ręcznie).")
    return lines


def _aiw_brief_text(w, b, mode):
    sender = aiw_sender(w)
    parts = [f"PRACOWNIK: {w.name}. Stanowisko: {w.role or '—'}. Maile po: {AIW_LANGS.get(w.market, 'polski')}. "
             f"Nadawca i podpis: {sender.get('full_name') or sender['name']}.",
             f"ZASADY OGÓLNE PRACOWNIKA: {w.rules or '—'}",
             "STAN CRM:\n" + "\n".join(f"- {x}" for x in aiw_setup_facts(w, dns=mode != "start")),
             f"POMYSŁ CZŁOWIEKA:\n{b.idea}"]
    rounds = aiw_json(b.rounds, [])
    for i, r in enumerate(rounds, 1):
        answers = r.get("odpowiedzi") or []
        qa = "\n".join(f"P: {q}\nO: {(answers[j] if j < len(answers) else '') or '(bez odpowiedzi)'}"
                       for j, q in enumerate(r.get("pytania") or []))
        parts.append(f"USTALENIA — RUNDA {i}:\n{qa}")
    if mode == "revise":
        parts.append("OBECNY PLAN (JSON):\n" + (b.plan or "{}"))
        notes = aiw_json(b.feedback, [])
        parts.append("UWAGI CZŁOWIEKA DO PLANU:\n" + (notes[-1] if notes else ""))
    orders = {
        "start": "Opracuj zlecenie: napisz, jak je rozumiesz, i zadaj pytania doprecyzowujące.",
        "answers": f"Człowiek odpowiedział (runda {len(rounds)} z najwyżej {AIW_BRIEF_MAX_ROUNDS}). Dopytaj tylko, jeśli "
                   "to naprawdę konieczne — inaczej pytania puste i pełny plan.",
        "plan": "Przygotuj pełny plan TERAZ: pytania puste. Czego nie wiesz, zapisz jako zasadę ostrożności.",
        "revise": "Popraw plan według uwag człowieka i oddaj CAŁY nowy plan (pytania puste).",
    }
    parts.append("POLECENIE: " + orders.get(mode, orders["start"]))
    return "\n\n".join(parts)


def aiw_process_brief(bid, mode):
    """Praca w tle: jedna runda opracowania zlecenia z Claude'em. Wynik zapisuje w zleceniu."""
    b = db.session.get(AiWorkerBrief, bid)
    w = db.session.get(AiWorker, b.worker_id) if b else None
    if b is None or w is None:
        return {"error": "nie ma takiego zlecenia"}
    rounds = aiw_json(b.rounds, [])
    if mode == "answers" and len(rounds) >= AIW_BRIEF_MAX_ROUNDS:
        mode = "plan"
    back = "gotowe" if mode == "revise" else ("pytania" if rounds else "szkic")
    try:
        res = _ai_forced_tool(AIW_MODEL, _aiw_brief_system(w), _aiw_brief_text(w, b, mode), AIW_BRIEF_TOOL,
                              max_tokens=16000)
    except Exception as e:
        app.logger.exception("aiw_process_brief")
        b.status, b.error, b.updated_at = back, f"Claude nie odpowiedział: {type(e).__name__}: {e}"[:300], datetime.utcnow()
        db.session.commit()
        return {"error": b.error}
    questions = [str(q).strip()[:600] for q in (res.get("pytania") or []) if str(q).strip()][:12]
    plan = res.get("plan") if isinstance(res.get("plan"), dict) else {}
    b.title = (str(res.get("tytul") or "").strip()[:200] or b.title)
    b.understanding = str(res.get("jak_rozumiem") or "").strip()[:6000] or b.understanding
    b.error, b.updated_at = None, datetime.utcnow()
    if questions and mode in ("start", "answers"):
        rounds.append({"pytania": questions, "odpowiedzi": []})
        b.rounds, b.status = json.dumps(rounds, ensure_ascii=False), "pytania"
        info = f"Claude ma {len(questions)} pytań"
    elif plan.get("zadania"):
        plan["tytul"] = b.title
        b.plan, b.status = json.dumps(plan, ensure_ascii=False), "gotowe"
        info = "Plan gotowy do sprawdzenia"
    else:
        b.status, b.error = back, "Claude nie oddał planu — kliknij jeszcze raz."
        db.session.commit()
        return {"error": b.error}
    aiw_log(w, "zlecenie", f"„{b.title}”: {info.lower()}")
    db.session.commit()
    return {"info": info}


def aiw_approve_brief(b, user):
    """Zatwierdzenie: cele z planu trafiają na kartę pracownika, a zlecenie do moje_zadanie."""
    w = db.session.get(AiWorker, b.worker_id)
    plan = aiw_json(b.plan, {})
    for c in plan.get("cele") or []:
        if not isinstance(c, dict) or not str(c.get("tytul") or "").strip():
            continue
        stage = c.get("etap_firmy") if c.get("etap_firmy") in AIW_PROGRESS[1:] else None
        due = parse_date(str(c.get("termin") or ""))
        db.session.add(AiWorkerGoal(worker_id=w.id, brief_id=b.id, title=str(c["tytul"]).strip()[:200],
                                    details=str(c.get("jak_mierzyc") or "").strip()[:4000] or None,
                                    target_count=_aiw_int(c.get("ile"), 1, 1, 100000), success_stage=stage,
                                    deadline=due.date() if due else None))
    for p in plan.get("przygotowanie") or []:  # przygotowanie z planu Claude'a
        if isinstance(p, dict) and str(p.get("co") or "").strip():
            aiw_add_need(w, p["co"], p.get("dlaczego"), kind=p.get("rodzaj") or "inne", who=p.get("kto") or "czlowiek",
                         blocking=bool(p.get("blokuje")), source="plan", brief_id=b.id)
    for p in aiw_crm_needs(w):  # braki, które CRM widzi sam
        aiw_add_need(w, p["co"], p["dlaczego"], kind=p["rodzaj"], who=p["kto"], blocking=p["blokuje"], source="crm",
                     brief_id=b.id)
    db.session.flush()
    blocking = AiWorkerNeed.query.filter_by(brief_id=b.id, status="otwarte", blocking=True).count()
    b.status = "przygot" if blocking else "zatwierdzone"
    b.approved_at, b.approved_by, b.updated_at = datetime.utcnow(), user["id"], datetime.utcnow()
    aiw_log(w, "zlecenie", f"„{b.title}” zatwierdzone przez {user['name']} — "
                           + (f"przygotowanie: {blocking} blokujących potrzeb; pracownik już szuka i przygotowuje, "
                              "wysyłka po ich załatwieniu." if blocking else "pracownik je dostał."))
    db.session.commit()


# ---------- widoki ----------

def _aiw_or_404(wid):
    w = db.session.get(AiWorker, wid)
    if w is None:
        abort(404)
    return w


def _aiw_brief_or_404(w, bid):
    b = db.session.get(AiWorkerBrief, bid)
    if b is None or b.worker_id != w.id:
        abort(404)
    return b


def _aiw_int(value, default, lo, hi):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


# --- co ważne dla osoby, która zarządza pracownikami: czy działa, czego chce ode mnie, jak idzie, sukcesy, problemy ---

AIW_TABS = [("przeglad", "Przegląd"), ("zlecenia", "Zlecenia"), ("firmy", "Firmy"), ("artefakty", "Artefakty"),
            ("dziennik", "Dziennik"), ("ustawienia", "Ustawienia")]
AIW_LOG_GROUPS = {"wszystko": ("Wszystko", None), "maile": ("Maile", ("mail_out", "mail_in", "oferta")),
                  "raporty": ("Raporty", ("raport",)), "eksperymenty": ("Eksperymenty", ("eksperyment",)),
                  "problemy": ("Problemy", ("korekta", "odbicie", "blokada", "potrzeba")),
                  "reszta": ("Reszta", ("system", "zlecenie", "cel", "etap", "firma", "artefakt", "wycena", "postep",
                                        "linkedin", "notatka"))}
_AIW_WIN_MARKS = tuple(f"→ {AIW_STAGE_LABELS[s]}" for s in ("zainteresowana", "oferta", "umowa"))


def aiw_tone(r):
    """Zdarzenie z dziennika: sukces (win), problem (bad) albo rutyna (None — nie pokazujemy w przeglądzie)."""
    text = r.text or ""
    if r.kind in ("mail_in", "oferta", "cel") or (r.kind == "etap" and any(m in text for m in _AIW_WIN_MARKS)):
        return "win"
    # potrzeby nie: otwarte są na górze w „Czeka na Was”, nie dublujemy ich w zdarzeniach
    if r.kind in ("korekta", "odbicie") or (r.kind == "system" and "automatycznie" in text):
        return "bad"
    return None


def aiw_events(worker_ids, limit=12, tone=None, days=None):
    """Ważne zdarzenia (sukcesy i problemy) — bez rutyny (maile wychodzące, dodane firmy, wyceny)."""
    if not worker_ids:
        return []
    q = AiWorkerLog.query.filter(AiWorkerLog.worker_id.in_(worker_ids), AiWorkerLog.kind.in_(
        ("mail_in", "oferta", "cel", "etap", "korekta", "odbicie", "system")))
    if days:
        q = q.filter(AiWorkerLog.created_at >= datetime.utcnow() - timedelta(days=days))
    out = []
    for r in q.order_by(AiWorkerLog.id.desc()).limit(limit * 10):
        t = aiw_tone(r)
        if t and (tone is None or t == tone):
            out.append((r, t))
            if len(out) >= limit:
                break
    return out


def aiw_kpis(worker_ids, days=7):
    """Liczby okresu: wysłane, odpowiedzi (i % odpowiedzi na zimne maile), zainteresowane, oferty, poprawki, odbicia."""
    k = {"wyslane": 0, "zimne": 0, "odpowiedzi": 0, "zainteresowane": 0, "oferty": 0, "poprawki": 0, "odbicia": 0}
    if worker_ids:
        rows = db.session.query(AiWorkerLog.kind, AiWorkerLog.text, AiWorkerLog.cold).filter(
            AiWorkerLog.worker_id.in_(worker_ids), AiWorkerLog.created_at >= datetime.utcnow() - timedelta(days=days),
            AiWorkerLog.kind.in_(("mail_out", "oferta", "mail_in", "etap", "korekta", "odbicie"))).all()
        for kind, text, cold in rows:
            if kind in ("mail_out", "oferta"):
                k["wyslane"] += 1
                k["zimne"] += 1 if cold else 0
            k["odpowiedzi"] += kind == "mail_in"
            k["oferty"] += kind == "oferta"
            k["poprawki"] += kind == "korekta"
            k["odbicia"] += kind == "odbicie"
            k["zainteresowane"] += kind == "etap" and f"→ {AIW_STAGE_LABELS['zainteresowana']}" in (text or "")
    k["procent_odpowiedzi"] = round(100 * k["odpowiedzi"] / k["zimne"]) if k["zimne"] else None
    return k


def aiw_action_items(workers):
    """„Czeka na Was”: potrzeby (⛔ najpierw), pytania Claude'a, plany do zatwierdzenia, LinkedIn, szkice zleceń."""
    by_id = {w.id: w for w in workers}
    if not by_id:
        return []
    items = []
    for n in aiw_unique_needs(AiWorkerNeed.query.filter(AiWorkerNeed.worker_id.in_(by_id), AiWorkerNeed.status == "otwarte")
                              .order_by(AiWorkerNeed.blocking.desc(), AiWorkerNeed.id)):
        items.append({"order": 0 if n.blocking else 3, "icon": "⛔" if n.blocking else "🙋", "need": n,
                      "worker": by_id[n.worker_id], "text": n.title, "sub": n.why or "",
                      "url": url_for("crm_ai_worker", wid=n.worker_id) + f"#potrzeba-{n.id}"})
    labels = {"pytania": (1, "❓", "Claude ma pytania do zlecenia", "Odpowiedz"),
              "gotowe": (2, "📋", "Plan zlecenia czeka na zatwierdzenie", "Sprawdź plan"),
              "szkic": (5, "✏️", "Szkic zlecenia czeka na opracowanie z Claude'em", "Opracuj")}
    for b in AiWorkerBrief.query.filter(AiWorkerBrief.worker_id.in_(by_id), AiWorkerBrief.status.in_(labels)):
        order, icon, text, cta = labels[b.status]
        items.append({"order": order, "icon": icon, "worker": by_id[b.worker_id], "text": f"{text}: {b.title or b.id}",
                      "sub": "", "cta": cta, "url": url_for("crm_ai_worker_brief", wid=b.worker_id, bid=b.id)})
    for wid, n in (db.session.query(AiWorkerLog.worker_id, db.func.count(AiWorkerLog.id))
                   .filter(AiWorkerLog.worker_id.in_(by_id), AiWorkerLog.kind == "linkedin", AiWorkerLog.done.is_(False))
                   .group_by(AiWorkerLog.worker_id)):
        items.append({"order": 4, "icon": "💼", "worker": by_id[wid], "text": f"Wiadomości na LinkedIn do wysłania: {n}",
                      "sub": "LinkedIn zabrania botów — wysyła człowiek.", "cta": "Pokaż",
                      "url": url_for("crm_ai_worker", wid=wid) + "#linkedin"})
    return sorted(items, key=lambda x: x["order"])


def aiw_head(w):
    """Stan pracownika jednym zdaniem: etykieta, ton (ok / czeka / problem) i co z tego wynika."""
    active = aiw_active_briefs(w)
    auto = w.status != "pracuje" and AiWorkerLog.query.filter(
        AiWorkerLog.worker_id == w.id, AiWorkerLog.kind == "system").order_by(AiWorkerLog.id.desc()).first()
    if w.status != "pracuje":
        if auto is not None and "automatycznie" in (auto.text or ""):
            return {"label": "⏸ Wstrzymany automatycznie", "tone": "bad", "why": auto.text}
        return {"label": "⏸ Wstrzymany", "tone": "idle", "why": "Nic nie robi, dopóki ktoś go nie uruchomi."}
    if not active:
        return {"label": "💤 Bez zlecenia", "tone": "wait", "why": "Uruchomiony, ale nie ma zatwierdzonego zlecenia."}
    if not any(b.status == "zatwierdzone" for b in active):
        return {"label": "🛠 Przygotowanie", "tone": "wait", "why": "Szuka i przygotowuje; wysyłka po załatwieniu ⛔."}
    return {"label": "▶ Pracuje", "tone": "ok", "why": aiw_time_problem(w) or ""}


def aiw_card(w):
    """Karta pracownika na liście: stan, główny cel z tempem, dziś, ostatnie ważne zdarzenie, co czeka."""
    goals = [g for g in AiWorkerGoal.query.filter_by(worker_id=w.id, status="aktywny").order_by(AiWorkerGoal.id)]
    last = aiw_events([w.id], limit=1)
    return {"head": aiw_head(w), "goal": aiw_goal_info(goals[0]) if goals else None, "more_goals": max(0, len(goals) - 1),
            "today": aiw_sent_today(w, cold_only=False), "cap": aiw_daily_cap(w),
            "briefs": [b.title or f"Zlecenie {b.id}" for b in aiw_active_briefs(w)],
            "last": last[0] if last else None, "seen": w.last_seen_at,
            "waiting": AiWorkerNeed.query.filter_by(worker_id=w.id, status="otwarte").count()
            + AiWorkerBrief.query.filter(AiWorkerBrief.worker_id == w.id,
                                         AiWorkerBrief.status.in_(("pytania", "gotowe"))).count()}


@app.route("/crm/pracownicy")
def crm_ai_workers():
    user = get_current_user(request)
    aiw_seed_once(user)
    workers = AiWorker.query.order_by(AiWorker.id).all()
    ids = [w.id for w in workers]
    return render_template("crm/pracownicy.html", workers=workers, cards={w.id: aiw_card(w) for w in workers},
                           actions=aiw_action_items(workers), kpis=aiw_kpis(ids), wins=aiw_events(ids, 8, "win", days=14),
                           checker=aiw_checker_stats(), names={w.id: w.name for w in workers}, to_local=to_local,
                           need_kinds=AIW_NEED_KINDS, need_who=AIW_NEED_WHO)


@app.route("/crm/pracownicy/nowy", methods=["POST"])
def crm_ai_worker_new():
    user = get_current_user(request)
    n = AiWorker.query.count() + 1
    w = AiWorker(name=f"Pracownik {n}", sender_id=user["id"], created_by=user["id"],
                 market=current_market() if current_market() in markets.MARKETS else _default_market())
    db.session.add(w)
    db.session.flush()
    aiw_log(w, "system", f"Utworzony przez {user['name']} — wstrzymany.")
    db.session.commit()
    return redirect(url_for("crm_ai_worker", wid=w.id))


@app.route("/crm/pracownicy/stop", methods=["POST"])
def crm_ai_workers_stop():
    user = get_current_user(request)
    for w in AiWorker.query.filter_by(status="pracuje").all():
        w.status = "wstrzymany"
        aiw_log(w, "system", f"⏸ Wstrzymany (wszyscy) przez {user['name']}")
    db.session.commit()
    return redirect(url_for("crm_ai_workers"))


@app.route("/crm/pracownicy/<int:wid>")
def crm_ai_worker(wid):
    """Strona pracownika w zakładkach. Przegląd = to, czego potrzebuje osoba zarządzająca; reszta na żądanie."""
    w = _aiw_or_404(wid)
    tab = request.args.get("tab") if request.args.get("tab") in dict(AIW_TABS) else "przeglad"
    sender = aiw_sender(w)
    ctx = {"w": w, "tab": tab, "tabs": AIW_TABS, "msg": request.args.get("msg"), "to_local": to_local,
           "icons": AIW_LOG_ICONS, "statuses": AIW_BRIEF_STATUSES, "need_kinds": AIW_NEED_KINDS,
           "need_who": AIW_NEED_WHO, "head": aiw_head(w), "sender": sender, "owner": aiw_owner(w),
           "tab_counts": {"zlecenia": AiWorkerBrief.query.filter(AiWorkerBrief.worker_id == w.id,
                                                                  AiWorkerBrief.status != "zakonczone").count(),
                          "firmy": AiWorkerTarget.query.filter_by(worker_id=w.id).count(),
                          "artefakty": AiWorkerArtifact.query.filter_by(worker_id=w.id).count()}}
    if tab == "przeglad":
        goals = AiWorkerGoal.query.filter_by(worker_id=w.id, status="aktywny").order_by(AiWorkerGoal.id).all()
        briefs = {b.id: b for b in AiWorkerBrief.query.filter_by(worker_id=w.id)}
        report = AiWorkerLog.query.filter_by(worker_id=w.id, kind="raport").order_by(AiWorkerLog.id.desc()).first()
        open_titles = {n.title for n in AiWorkerNeed.query.filter_by(worker_id=w.id, status="otwarte")}
        problems = [n["co"] for n in aiw_crm_needs(w) if n["co"] not in open_titles] \
            if w.status == "pracuje" or aiw_active_briefs(w) else []
        ctx.update(actions=aiw_action_items([w]), goals=[(aiw_goal_info(g), briefs.get(g.brief_id)) for g in goals],
                   kpis=aiw_kpis([w.id]), today=aiw_sent_today(w), today_all=aiw_sent_today(w, cold_only=False),
                   cap=aiw_daily_cap(w), report=report, events=aiw_events([w.id], 12), problems=problems,
                   arts=AiWorkerArtifact.query.filter_by(worker_id=w.id).order_by(AiWorkerArtifact.updated_at.desc())
                   .limit(4).all(), active=aiw_active_briefs(w),
                   linkedin=AiWorkerLog.query.filter_by(worker_id=w.id, kind="linkedin", done=False)
                   .order_by(AiWorkerLog.id.desc()).limit(30).all())
    elif tab == "zlecenia":
        briefs = AiWorkerBrief.query.filter_by(worker_id=w.id).order_by(AiWorkerBrief.id.desc()).all()
        goals = AiWorkerGoal.query.filter_by(worker_id=w.id).order_by(AiWorkerGoal.id).all()
        ctx.update(briefs=briefs, goals=goals, goal_info={g.id: aiw_goal_info(g) for g in goals})
    elif tab == "firmy":
        stage = request.args.get("etap", "")
        q = AiWorkerTarget.query.filter_by(worker_id=w.id)
        if stage in AIW_STAGE_LABELS:
            q = q.filter_by(stage=stage)
        targets = q.order_by(AiWorkerTarget.updated_at.desc()).limit(500).all()
        ctx.update(targets=targets, stage=stage, counts=aiw_counts(w), aiw_stages=AIW_STAGES,
                   warm={t.id for t in targets if aiw_warm(t)},
                   counted=[g for g in AiWorkerGoal.query.filter_by(worker_id=w.id, status="aktywny")
                            if g.success_stage in AIW_PROGRESS])
    elif tab == "artefakty":
        ctx.update(artifacts=AiWorkerArtifact.query.filter_by(worker_id=w.id)
                   .order_by(AiWorkerArtifact.updated_at.desc()).all())
    elif tab == "dziennik":
        group = request.args.get("grupa") if request.args.get("grupa") in AIW_LOG_GROUPS else "wszystko"
        q = AiWorkerLog.query.filter_by(worker_id=w.id)
        if AIW_LOG_GROUPS[group][1]:
            q = q.filter(AiWorkerLog.kind.in_(AIW_LOG_GROUPS[group][1]))
        ctx.update(log=q.order_by(AiWorkerLog.id.desc()).limit(300).all(), group=group, groups=AIW_LOG_GROUPS,
                   needs_done=AiWorkerNeed.query.filter(AiWorkerNeed.worker_id == w.id, AiWorkerNeed.status != "otwarte")
                   .order_by(AiWorkerNeed.resolved_at.desc()).limit(20).all())
    else:  # ustawienia
        login, _pwd = _mailbox_for(sender)
        ctx.update(fixed_rules=aiw_fixed_rules(w), prompt=aiw_agent_prompt(w), token=aiw_token(w), cfg=aiw_cfg(w),
                   mcp_url=request.host_url.rstrip("/") + url_for("mcp_ai_worker", wid=w.id),
                   box_key=aiw_mailbox_key(w), mailbox_ok=bool(login) and not aiw_own_mailbox_problem(w))
    return render_template("crm/pracownik.html", **ctx)


@app.route("/crm/pracownicy/<int:wid>/ustawienia", methods=["POST"])
def crm_ai_worker_settings(wid):
    w, f, user = _aiw_or_404(wid), request.form, get_current_user(request)
    old_box = aiw_box_id(w)
    w.name = (f.get("name") or w.name).strip()[:80] or w.name
    w.role = (f.get("role") or "").strip()[:4000] or None
    w.rules = (f.get("rules") or "").replace("\r\n", "\n").strip()[:20000] or None
    w.sender_id = _assistant_resolve_user(f.get("sender_id"), w.sender_id or user["id"])
    if f.get("market") in markets.MARKETS:
        w.market = f["market"]
    w.max_per_day = _aiw_int(f.get("max_per_day"), w.max_per_day, 0, 200)
    w.hour_from = _aiw_int(f.get("hour_from"), w.hour_from, 0, 23)
    w.hour_to = _aiw_int(f.get("hour_to"), w.hour_to, w.hour_from + 1, 24)
    w.min_gap_min = _aiw_int(f.get("min_gap_min"), w.min_gap_min, 1, 240)
    w.max_touches = _aiw_int(f.get("max_touches"), w.max_touches, 1, 10)
    w.days_between = _aiw_int(f.get("days_between"), w.days_between, 1, 60)
    w.weekdays_only = f.get("weekdays_only") == "1"
    w.updated_at = datetime.utcnow()
    box = (f.get("skrzynka") or "").strip().lower()
    if box and not EMAIL_RE.match(box):
        db.session.rollback()
        return redirect(url_for("crm_ai_worker", wid=w.id, tab="ustawienia", msg="Niepoprawny adres skrzynki pracownika."))
    cfg = aiw_cfg(w)
    aiw_set_cfg(w, rozgrzewka=f.get("rozgrzewka") == "1", start=_aiw_int(f.get("rozgrzewka_start"), cfg["start"], 1, 200),
                krok=_aiw_int(f.get("rozgrzewka_krok"), cfg["krok"], 0, 100), skrzynka=box,
                nadawca=(f.get("nadawca") or "").strip()[:80])
    if aiw_box_id(w) != old_box:  # inna skrzynka nadawcy → rozgrzewka od początku (jej reputacja jest osobna)
        aiw_set_cfg(w, rozgrzewka_od=datetime.utcnow().isoformat(timespec="seconds"))
        aiw_log(w, "system", f"Nowa skrzynka nadawcy ({aiw_box_id(w)}) — rozgrzewka od {aiw_cfg(w)['start']} maili dziennie.")
    aiw_log(w, "system", f"Ustawienia zmienione przez {user['name']}")
    db.session.commit()
    return redirect(url_for("crm_ai_worker", wid=w.id, tab="ustawienia", msg="Zapisano ustawienia."))


@app.route("/crm/pracownicy/<int:wid>/status", methods=["POST"])
def crm_ai_worker_status(wid):
    w, user = _aiw_or_404(wid), get_current_user(request)
    new = "pracuje" if request.form.get("status") == "pracuje" else "wstrzymany"
    if new != w.status:
        w.status = new
        aiw_log(w, "system", f"{'▶ Uruchomiony' if new == 'pracuje' else '⏸ Wstrzymany'} przez {user['name']}")
        db.session.commit()
    return redirect(url_for("crm_ai_worker", wid=w.id))


@app.route("/crm/pracownicy/<int:wid>/klucz", methods=["POST"])
def crm_ai_worker_token(wid):
    """Nowy klucz konektora pracownika — stary przestaje działać od razu (agenta trzeba przepiąć na nowy)."""
    w, user = _aiw_or_404(wid), get_current_user(request)
    aiw_token(w, renew=True)
    aiw_log(w, "system", f"🔑 Nowy klucz konektora ({user['name']}) — stary nie działa.")
    db.session.commit()
    return redirect(url_for("crm_ai_worker", wid=w.id, tab="ustawienia", msg="Nowy klucz gotowy — wpisz go w agencie.") + "#podlaczenie")


@app.route("/crm/pracownicy/<int:wid>/cel/<int:gid>", methods=["POST"])
def crm_ai_worker_goal(wid, gid):
    w, user = _aiw_or_404(wid), get_current_user(request)
    g = db.session.get(AiWorkerGoal, gid)
    if g is None or g.worker_id != w.id:
        abort(404)
    st = request.form.get("status")
    if st in ("aktywny", "osiagniety", "zakonczony") and st != g.status:
        g.status = st
        g.done_at = None if st == "aktywny" else datetime.utcnow()
        aiw_log(w, "cel", f"Cel „{g.title}” → {st} ({user['name']})")
        db.session.commit()
    return redirect(url_for("crm_ai_worker", wid=w.id, tab="zlecenia"))


@app.route("/crm/pracownicy/<int:wid>/firmy", methods=["POST"])
def crm_ai_worker_targets_add(wid):
    w = _aiw_or_404(wid)
    gid = request.form.get("goal_id")
    added, skipped = aiw_add_targets(w, aiw_parse_paste(request.form.get("paste")), "czlowiek",
                                     int(gid) if (gid or "").isdigit() else None)
    db.session.commit()
    msg = f"Dodano {len(added)} firm." + (f" Pominięto {len(skipped)}: " + "; ".join(
        f"{s['firma'] or s['email']} ({s['powod']})" for s in skipped[:8]) if skipped else "")
    return redirect(url_for("crm_ai_worker", wid=w.id, tab="firmy", msg=msg))


@app.route("/crm/pracownicy/<int:wid>/firma/<int:tid>", methods=["POST"])
def crm_ai_worker_target(wid, tid):
    w, user = _aiw_or_404(wid), get_current_user(request)
    t = db.session.get(AiWorkerTarget, tid)
    if t is None or t.worker_id != w.id:
        abort(404)
    stage = request.form.get("stage")
    if stage in AIW_STAGE_LABELS:
        if stage in ("zainteresowana", "oferta", "umowa"):
            aiw_make_lead(w, t)
        aiw_set_stage(w, t, stage, user["name"])
        db.session.commit()
    return redirect(url_for("crm_ai_worker", wid=w.id, tab="firmy", etap=request.form.get("etap") or None))


@app.route("/crm/pracownicy/<int:wid>/wpis/<int:lid>/zrobione", methods=["POST"])
def crm_ai_worker_log_done(wid, lid):
    w = _aiw_or_404(wid)
    row = db.session.get(AiWorkerLog, lid)
    if row is None or row.worker_id != w.id:
        abort(404)
    row.done = True
    db.session.commit()
    return redirect(url_for("crm_ai_worker", wid=w.id) + "#linkedin")


# --- zlecenia ---

@app.route("/crm/pracownicy/<int:wid>/zlecenie", methods=["POST"])
def crm_ai_worker_brief_new(wid):
    w, user = _aiw_or_404(wid), get_current_user(request)
    idea = (request.form.get("idea") or "").replace("\r\n", "\n").strip()[:30000]
    if not idea:
        return redirect(url_for("crm_ai_worker", wid=w.id, tab="zlecenia", msg="Opisz pomysł na zlecenie."))
    b = AiWorkerBrief(worker_id=w.id, idea=idea, created_by=user["id"],
                      title=(request.form.get("title") or "").strip()[:200] or None)
    db.session.add(b)
    db.session.flush()
    aiw_log(w, "zlecenie", f"Nowy szkic zlecenia ({user['name']}): {(b.title or idea)[:120]}")
    db.session.commit()
    return redirect(url_for("crm_ai_worker_brief", wid=w.id, bid=b.id))


@app.route("/crm/pracownicy/<int:wid>/zlecenie/<int:bid>")
def crm_ai_worker_brief(wid, bid):
    w = _aiw_or_404(wid)
    b = _aiw_brief_or_404(w, bid)
    return render_template(
        "crm/pracownik_zlecenie.html", w=w, b=b, plan=aiw_json(b.plan, {}), rounds=aiw_json(b.rounds, []),
        feedback=aiw_json(b.feedback, []), statuses=AIW_BRIEF_STATUSES, stage_labels=AIW_STAGE_LABELS,
        stale=b.status == "opracowanie" and b.updated_at and datetime.utcnow() - b.updated_at > AIW_BRIEF_STALE,
        goals=AiWorkerGoal.query.filter_by(brief_id=b.id).order_by(AiWorkerGoal.id).all(), goal_info=aiw_goal_info,
        needs=AiWorkerNeed.query.filter_by(brief_id=b.id).order_by(AiWorkerNeed.status.desc(),
                                                                  AiWorkerNeed.blocking.desc(), AiWorkerNeed.id).all(),
        need_kinds=AIW_NEED_KINDS, need_who=AIW_NEED_WHO,
        ai_on=_ai_client() is not None, max_rounds=AIW_BRIEF_MAX_ROUNDS, to_local=to_local,
        msg=request.args.get("msg"))


@app.route("/crm/pracownicy/<int:wid>/zlecenie/<int:bid>/pomysl", methods=["POST"])
def crm_ai_worker_brief_save(wid, bid):
    w = _aiw_or_404(wid)
    b = _aiw_brief_or_404(w, bid)
    if b.status == "szkic":
        b.idea = (request.form.get("idea") or b.idea).replace("\r\n", "\n").strip()[:30000] or b.idea
        b.title = (request.form.get("title") or "").strip()[:200] or b.title
        b.updated_at = datetime.utcnow()
        db.session.commit()
    return redirect(url_for("crm_ai_worker_brief", wid=w.id, bid=b.id, msg="Zapisano."))


@app.route("/crm/pracownicy/<int:wid>/zlecenie/<int:bid>/opracuj", methods=["POST"])
def crm_ai_worker_brief_process(wid, bid):
    """Jedna runda z Claude'em w tle: start | answers (odpowiedzi na pytania) | plan (bez dalszych pytań) | revise
    (uwagi do planu) | retry (ponów przerwane opracowanie)."""
    w = _aiw_or_404(wid)
    b = _aiw_brief_or_404(w, bid)
    f = request.form
    mode = f.get("mode") if f.get("mode") in ("start", "answers", "plan", "revise", "retry") else "start"
    if b.status in ("zatwierdzone", "zakonczone"):
        return jsonify({"error": "Zatwierdzonego zlecenia nie opracowuje się od nowa — dodaj nowe zlecenie."}), 400
    if b.status == "opracowanie" and b.updated_at and datetime.utcnow() - b.updated_at < AIW_BRIEF_STALE:
        return jsonify({"error": "Claude już nad tym pracuje — chwilę."}), 409
    if _ai_client() is None:
        return jsonify({"error": "Brak ANTHROPIC_API_KEY w Railway — Claude nie opracuje zlecenia."}), 400
    rounds = aiw_json(b.rounds, [])
    if mode == "retry":
        last_answered = bool(rounds and any(rounds[-1].get("odpowiedzi") or []))
        mode = ("revise" if b.plan and aiw_json(b.feedback, []) else "answers" if last_answered
                else "plan" if rounds else "start")
    elif mode == "revise":
        note = (f.get("feedback") or "").strip()[:8000]
        if not note:
            return jsonify({"error": "Napisz, co poprawić w planie."}), 400
        b.feedback = json.dumps(aiw_json(b.feedback, []) + [note], ensure_ascii=False)
    if b.status == "szkic" and f.get("idea"):
        b.idea = f["idea"].replace("\r\n", "\n").strip()[:30000] or b.idea
    if mode in ("answers", "plan") and rounds and any(k.startswith("odp_") for k in f):
        rounds[-1]["odpowiedzi"] = [(f.get(f"odp_{i}") or "").strip()[:4000] for i in range(len(rounds[-1]["pytania"]))]
        b.rounds = json.dumps(rounds, ensure_ascii=False)
    if mode == "answers" and not rounds:
        mode = "start"
    b.status, b.error, b.updated_at = "opracowanie", None, datetime.utcnow()
    db.session.commit()
    jid = _start_job("Claude opracowuje zlecenie", aiw_process_brief, b.id, mode)
    return jsonify({"jid": jid, "poll": url_for("crm_job", jid=jid, format="json")})


@app.route("/crm/pracownicy/<int:wid>/zlecenie/<int:bid>/zatwierdz", methods=["POST"])
def crm_ai_worker_brief_approve(wid, bid):
    w, user = _aiw_or_404(wid), get_current_user(request)
    b = _aiw_brief_or_404(w, bid)
    if b.status != "gotowe" or not aiw_json(b.plan, {}).get("zadania"):
        return redirect(url_for("crm_ai_worker_brief", wid=w.id, bid=b.id, msg="Najpierw plan od Claude'a."))
    aiw_approve_brief(b, user)
    return redirect(url_for("crm_ai_worker_brief", wid=w.id, bid=b.id, msg=f"Zlecenie „{b.title}” zatwierdzone."))


@app.route("/crm/pracownicy/<int:wid>/potrzeba/<int:nid>", methods=["POST"])
def crm_ai_worker_need(wid, nid):
    """Człowiek załatwia potrzebę pracownika: zrobione / pomijamy (z odpowiedzią) albo otwiera ją ponownie."""
    w, user = _aiw_or_404(wid), get_current_user(request)
    n = db.session.get(AiWorkerNeed, nid)
    if n is None or n.worker_id != w.id:
        abort(404)
    action = request.form.get("action")
    n.answer = (request.form.get("answer") or "").strip()[:4000] or n.answer
    if action in ("zrobione", "pominiete"):
        # ta sama potrzeba w innych zleceniach (bliźniaki) — załatwiona tym samym kliknięciem
        for x in [n] + AiWorkerNeed.query.filter(AiWorkerNeed.worker_id == w.id, AiWorkerNeed.status == "otwarte",
                                                 AiWorkerNeed.title == n.title, AiWorkerNeed.id != n.id).all():
            x.status, x.resolved_at, x.resolved_by, x.answer = action, datetime.utcnow(), user["id"], n.answer
        aiw_log(w, "potrzeba", f"{'✓ Zrobione' if action == 'zrobione' else '↷ Pomijamy'} ({user['name']}): {n.title}"
                + (f" — {n.answer}" if n.answer else ""))
    elif action == "otworz":
        n.status, n.resolved_at = "otwarte", None
    aiw_advance_briefs(w)
    db.session.commit()
    back = request.form.get("back") or ""
    if back.isdigit():
        return redirect(url_for("crm_ai_worker_brief", wid=w.id, bid=int(back)) + "#przygotowanie")
    return redirect(url_for("crm_ai_worker", wid=w.id))


@app.route("/crm/pracownicy/<int:wid>/zlecenie/<int:bid>/start", methods=["POST"])
def crm_ai_worker_brief_start(wid, bid):
    """Start mimo otwartych potrzeb (decyzja człowieka) — pracownik może wysyłać."""
    w, user = _aiw_or_404(wid), get_current_user(request)
    b = _aiw_brief_or_404(w, bid)
    if b.status == "przygot":
        b.status, b.updated_at = "zatwierdzone", datetime.utcnow()
        aiw_log(w, "zlecenie", f"„{b.title}”: start mimo otwartych potrzeb ({user['name']}).")
        db.session.commit()
    return redirect(url_for("crm_ai_worker_brief", wid=w.id, bid=b.id))


@app.route("/crm/pracownicy/<int:wid>/zlecenie/<int:bid>/zakoncz", methods=["POST"])
def crm_ai_worker_brief_finish(wid, bid):
    w, user = _aiw_or_404(wid), get_current_user(request)
    b = _aiw_brief_or_404(w, bid)
    if b.status != "zakonczone":
        b.status, b.updated_at = "zakonczone", datetime.utcnow()
        for g in AiWorkerGoal.query.filter_by(brief_id=b.id, status="aktywny").all():
            g.status, g.done_at = "zakonczony", datetime.utcnow()
        for n in AiWorkerNeed.query.filter_by(brief_id=b.id, status="otwarte").all():
            n.status, n.resolved_at, n.resolved_by, n.answer = "pominiete", datetime.utcnow(), user["id"], "zlecenie zakończone"
        aiw_log(w, "zlecenie", f"„{b.title or b.id}” zakończone przez {user['name']}")
        db.session.commit()
    return redirect(url_for("crm_ai_worker", wid=w.id, tab="zlecenia"))


# --- artefakty ---

def _aiw_artifact_or_404(w, aid):
    a = db.session.get(AiWorkerArtifact, aid)
    if a is None or a.worker_id != w.id:
        abort(404)
    return a


@app.route("/crm/pracownicy/<int:wid>/artefakt/<int:aid>")
def crm_ai_worker_artifact(wid, aid):
    w = _aiw_or_404(wid)
    a = _aiw_artifact_or_404(w, aid)
    table = None
    if a.fmt == "csv" and a.content:
        try:
            table = list(_aiw_csv.reader(_aiw_io.StringIO(a.content)))[:1000]
        except _aiw_csv.Error:
            table = None
    return render_template("crm/pracownik_artefakt.html", w=w, a=a, table=table, to_local=to_local,
                           size=len(a.data or b"") if a.fmt == "file" else len(a.content or ""))


@app.route("/crm/pracownicy/<int:wid>/artefakt/<int:aid>/plik")
def crm_ai_worker_artifact_raw(wid, aid):
    """Surowy artefakt. Nagłówek CSP sandbox: strona albo SVG od pracownika nie ma dostępu do CRM (ciasteczek, API)."""
    w = _aiw_or_404(wid)
    a = _aiw_artifact_or_404(w, aid)
    if a.fmt == "file":
        data, mime, name = a.data or b"", a.mime or "application/octet-stream", a.filename or f"artefakt-{a.id}"
    else:
        ext = {"markdown": "md", "html": "html", "csv": "csv", "json": "json"}.get(a.fmt, "txt")
        mime = {"html": "text/html", "csv": "text/csv", "json": "application/json", "markdown": "text/markdown"}.get(
            a.fmt, "text/plain") + "; charset=utf-8"
        base = re.sub(r"[^\w.-]+", "_", a.title)[:80] or f"artefakt-{a.id}"
        data, name = (a.content or "").encode("utf-8"), f"{base}.{ext}"
    inline = mime.startswith(("image/", "application/pdf", "text/plain", "text/html"))
    resp = app.response_class(data, content_type=mime)
    # piaskownica: osobne (puste) pochodzenie, bez zapytań sieciowych — skrypty i style artefaktu działają, CRM nie jest widoczny
    resp.headers["Content-Security-Policy"] = ("sandbox allow-scripts allow-popups; default-src * data: blob: "
                                               "'unsafe-inline'; connect-src 'none'; form-action 'none'")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Disposition"] = f"{'inline' if inline else 'attachment'}; filename=\"{name}\""
    return resp
