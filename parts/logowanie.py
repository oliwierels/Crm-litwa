# Część crm.py — wspólna dla CRM PL i CRM LT/DE (ten sam plik w obu repozytoriach; zmiana tutaj = zmiana w obu).
# Wczytywana przez _include("logowanie") w tym miejscu crm.py, w którym ten kod był wcześniej — działa w przestrzeni
# nazw crm.py (te same modele, ustawienia i funkcje), więc kolejność i zachowanie są takie jak przed podziałem.
# Temat: logowanie do CRM i bezpieczeństwo stron
#
# - hasło z CRM_PASSWORD (Railway), sesja 30 dni, zmiana hasła wylogowuje wszystkich,
# - blokada zgadywania: LOGIN_MAX_FAILS nieudanych prób z jednego adresu albo LOGIN_GLOBAL_MAX ze wszystkich adresów
#   razem (zgadywanie rozproszone) w oknie LOGIN_WINDOW_S; zalogowanych to nie dotyczy,
# - nagłówki bezpieczeństwa na każdej odpowiedzi (HSTS, zakaz osadzania w obcych stronach, nosniff, Referer),
# - strażnik (health_security): CRM na Railway bez hasła, z krótkim hasłem albo bez stałego SECRET_KEY.

from urllib.parse import urlparse

LOGIN_MAX_FAILS = 8
LOGIN_GLOBAL_MAX = 100
LOGIN_WINDOW_S = 15 * 60
LOGIN_MIN_LEN = 12
USER_COOKIE_AGE = 60 * 60 * 24 * 365
_login_fails = {}
_login_global = []
_login_lock = threading.Lock()


def crm_password():
    return os.environ.get("CRM_PASSWORD", "").strip()


def on_railway():
    return bool(os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_PUBLIC_DOMAIN"))


def _auth_marker(pwd):
    # zmiana hasła w Railway wylogowuje wszystkich
    return hmac.new(app.config["SECRET_KEY"].encode(), b"crm-login:" + pwd.encode(), hashlib.sha256).hexdigest()


def _password_ok(given, pwd):
    """Porównanie w stałym czasie, także co do długości (porównujemy skróty HMAC, nie same hasła)."""
    key = app.config["SECRET_KEY"].encode()
    mac = lambda s: hmac.new(key, b"crm-pass:" + s.encode(), hashlib.sha256).digest()  # noqa: E731
    return hmac.compare_digest(mac(given), mac(pwd))


def _client_ip():
    return (request.remote_addr or "")[:64]


def _safe_next(target):
    return target if target and target.startswith("/") and not target.startswith("//") else url_for("crm_dashboard")


def _safe_back():
    """Powrót na poprzednią stronę CRM — tylko w obrębie tego CRM (Referer z obcej strony → pulpit)."""
    ref = urlparse(request.referrer or "")
    if ref.netloc and ref.netloc != request.host:
        return url_for("crm_dashboard")
    return _safe_next(ref.path + (f"?{ref.query}" if ref.query else ""))


def set_user_cookie(resp, uid):
    """Kto pracuje w CRM (wybór osoby) — ciasteczko czytane tylko przez serwer, chronione jak sesja."""
    resp.set_cookie("crm_user", str(uid), max_age=USER_COOKIE_AGE, httponly=True, samesite="Lax",
                    secure=bool(app.config.get("SESSION_COOKIE_SECURE")))
    return resp


def _login_blocked(ip, now):
    """(blokada?, komunikat) — limit na adres i limit łączny; przy okazji czyści stare wpisy."""
    with _login_lock:
        fails = [t for t in _login_fails.get(ip, []) if now - t < LOGIN_WINDOW_S]
        if fails:
            _login_fails[ip] = fails
        else:
            _login_fails.pop(ip, None)
        _login_global[:] = [t for t in _login_global if now - t < LOGIN_WINDOW_S]
        if len(_login_fails) > 5000:  # zgadywanie z wielu adresów nie zapcha pamięci
            for k in [k for k, v in _login_fails.items() if not v or now - v[-1] >= LOGIN_WINDOW_S]:
                _login_fails.pop(k, None)
        if len(fails) >= LOGIN_MAX_FAILS:
            return True, "Za dużo nieudanych prób — spróbuj ponownie za kwadrans."
        if len(_login_global) >= LOGIN_GLOBAL_MAX:
            return True, "Logowanie chwilowo wstrzymane (bardzo dużo nieudanych prób) — spróbuj ponownie za kwadrans."
    return False, None


def _login_failed(ip, now):
    with _login_lock:
        _login_fails.setdefault(ip, []).append(now)
        _login_global.append(now)
        n = len(_login_fails[ip])
    app.logger.warning("logowanie: nieudana próba z %s (%d z tego adresu w ciągu %d min)", ip, n, LOGIN_WINDOW_S // 60)


@app.before_request
def _require_login():
    pwd = crm_password()
    if not pwd or request.endpoint in PUBLIC_ENDPOINTS or request.endpoint is None:
        return None
    if hmac.compare_digest(str(session.get("auth", "")), _auth_marker(pwd)):
        return None
    if (request.headers.get("X-Requested-With") == "fetch" or request.is_json
            or request.path.startswith("/crm/api/") or "application/json" in request.headers.get("Accept", "")):
        return jsonify({"error": "Sesja wygasła — zaloguj się ponownie"}), 401
    # request.script_root: osobny adres rynku (/de, /lt) — po zalogowaniu wracamy pod ten sam adres
    nxt = request.script_root + request.full_path.rstrip("?") if request.method == "GET" else url_for("crm_dashboard")
    return redirect(url_for("crm_login", next=nxt))


@app.route("/crm/login", methods=["GET", "POST"])
def crm_login():
    pwd = crm_password()
    nxt = _safe_next(request.values.get("next", ""))
    if not pwd:
        return redirect(nxt)
    error, status = None, 200
    if request.method == "POST":
        ip, now = _client_ip(), time.time()
        blocked, msg = _login_blocked(ip, now)
        if blocked:
            error, status = msg, 429
            app.logger.warning("logowanie: zablokowana próba z %s — %s", ip, msg)
        elif _password_ok(request.form.get("password", ""), pwd):
            session.clear()  # nowa sesja po zalogowaniu (bez przejmowania starej)
            session.permanent = True
            session["auth"] = _auth_marker(pwd)
            with _login_lock:
                _login_fails.pop(ip, None)
            resp = make_response(redirect(nxt))
            try:
                uid = int(request.form.get("user_id", ""))
            except ValueError:
                uid = None
            if uid in USERS_BY_ID:
                set_user_cookie(resp, uid)
            return resp
        else:
            _login_failed(ip, now)
            error, status = "Nieprawidłowe hasło", 401
    return render_template("crm/login.html", error=error, next=nxt, current=get_current_user(request)), status


@app.route("/crm/logout")
def crm_logout():
    session.clear()
    return redirect(url_for("crm_login") if crm_password() else url_for("crm_dashboard"))


# ---------- nagłówki bezpieczeństwa ----------
_FRAMEABLE = {"lead_form", "viber_phone"}  # formularz dla klienta może być osadzony na stronie www firmy


@app.after_request
def _security_headers(resp):
    """Każda odpowiedź: przeglądarka nie zgaduje typu pliku, nie wysyła pełnych adresów CRM do obcych stron,
    nie pozwala osadzić CRM w cudzej stronie (podstępne kliknięcia) i łączy się tylko po https."""
    try:
        h = resp.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.endpoint not in _FRAMEABLE:
            h.setdefault("X-Frame-Options", "SAMEORIGIN")
        if request.is_secure:
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        if crm_password() and request.endpoint not in PUBLIC_ENDPOINTS and "Cache-Control" not in h:
            h["Cache-Control"] = "private"  # dane klientów nie zostają w pamięci serwerów pośredniczących
    except Exception:
        app.logger.exception("security_headers")
    return resp


def health_security():
    """Alarmy strażnika o bezpieczeństwie CRM działającego na Railway (lokalnie i w testach — nic)."""
    if not on_railway():
        return {}
    found, pwd = {}, crm_password()
    if not pwd:
        found["security:password"] = {
            "level": "red", "title": "CRM bez hasła — każdy, kto zna adres, widzi leady i dane klientów",
            "detail": "Ustaw CRM_PASSWORD w Railway (serwis CRM → Variables → New Variable). Po zapisaniu Railway sam "
                      "wdroży CRM ponownie, a wejście będzie wymagało hasła."}
    elif len(pwd) < LOGIN_MIN_LEN:
        found["security:password"] = {
            "level": "yellow", "title": f"Hasło do CRM jest krótkie (mniej niż {LOGIN_MIN_LEN} znaków)",
            "detail": "Ustaw dłuższe CRM_PASSWORD w Railway — po zmianie wszyscy logują się raz nowym hasłem."}
    if not os.environ.get("SECRET_KEY", "").strip():
        found["security:secret_key"] = {
            "level": "red", "title": "Brak stałego klucza sesji — po każdym restarcie wszyscy są wylogowani",
            "detail": "Ustaw SECRET_KEY w Railway: długi losowy ciąg (co najmniej 32 znaki)."}
    return found
