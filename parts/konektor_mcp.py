# Część crm.py — wspólna dla CRM PL i CRM LT/DE (ten sam plik w obu repozytoriach; zmiana tutaj = zmiana w obu).
# Wczytywana przez _include("konektor_mcp") w tym miejscu crm.py, w którym ten kod był wcześniej — działa w przestrzeni
# nazw crm.py (te same modele, ustawienia i funkcje), więc kolejność i zachowanie są takie jak przed podziałem.
# Temat: konektor MCP (czat Claude ↔ CRM)
#
# Dwa adresy, ten sam konektor (MCP_SECRET w Railway; bez niego konektora nie ma):
# - /mcp/<osoba> + nagłówek „Authorization: Bearer <MCP_SECRET>” (albo „X-MCP-Secret”) — sekret nie trafia do logów
#   Railway (logi zapisują adres, a nie nagłówki). Tak podłączamy Claude Code i claude.ai z „Request headers”.
# - /mcp/<MCP_SECRET>/<osoba> — dawny adres z sekretem w ścieżce, dla konektorów claude.ai bez nagłówków. Działa,
#   dopóki MCP_URL_SECRET nie jest ustawione na 0; strona „Stan CRM” pokazuje, kiedy był ostatnio użyty.

_MCP_PROTOCOL_FALLBACK = "2025-06-18"
_MCP_USE_KEY = "mcp_last_use_{}"  # kiedy ostatnio użyto konektora przez nagłówek / przez adres z sekretem


def _mcp_tools_payload():
    return [
        {"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]}
        for t in ASSISTANT_TOOLS
    ]


def mcp_url_secret_allowed():
    return os.environ.get("MCP_URL_SECRET", "1").strip() != "0"


def _mcp_header_secret():
    auth = request.headers.get("Authorization", "").strip()
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return request.headers.get("X-MCP-Secret", "").strip()


def _mcp_secret_ok(given, configured):
    # porównanie w stałym czasie (bajty — nagłówek może mieć znaki spoza ASCII)
    return bool(given) and hmac.compare_digest(given.encode(), configured.encode())


def _mcp_note_use(via):
    """Zapisuje (najwyżej raz na godzinę), że konektor przyszedł nagłówkiem albo adresem z sekretem."""
    try:
        key = _MCP_USE_KEY.format(via)
        last = health.parse(get_setting(key))
        now = datetime.utcnow()
        if last is None or now - last >= timedelta(hours=1):
            set_setting(key, health.iso(now))
            db.session.commit()
    except Exception:
        db.session.rollback()


def mcp_status():
    """Stan konektora dla strony „Stan CRM”: czy jest, którędy przychodzi i czy można już wyłączyć dawny adres."""
    try:
        header, url = (health.parse(get_setting(_MCP_USE_KEY.format(v))) for v in ("header", "url"))
    except Exception:
        db.session.rollback()
        header = url = None
    return {"configured": bool(os.environ.get("MCP_SECRET", "").strip()), "url_allowed": mcp_url_secret_allowed(),
            "header": header, "url": url, "url_recent": bool(url and datetime.utcnow() - url < timedelta(days=7))}


app.jinja_env.globals.update(mcp_status=mcp_status)


@app.route("/mcp/<username>", methods=["POST", "GET", "DELETE"], defaults={"secret": None})
@app.route("/mcp/<secret>/<username>", methods=["POST", "GET", "DELETE"])
def mcp_endpoint(username, secret=None):
    configured = os.environ.get("MCP_SECRET", "").strip()
    if not configured:  # bez skonfigurowanego sekretu konektor nie istnieje
        abort(404)
    if secret is None:
        if not _mcp_secret_ok(_mcp_header_secret(), configured):
            return jsonify({"error": "Brak albo zły sekret konektora — wyślij nagłówek Authorization: Bearer <MCP_SECRET>"}), 401
        via = "header"
    else:
        if not mcp_url_secret_allowed() or not _mcp_secret_ok(secret, configured):
            abort(404)
        via = "url"
    user = next((u for u in USERS if u["name"].lower() == username.lower()), None)
    if not user:
        abort(404)
    if request.method != "POST":
        return "", 405
    _mcp_note_use(via)

    payload = request.get_json(silent=True)
    if payload is None:
        abort(400)

    def handle(req):
        method = req.get("method")
        rid = req.get("id")
        params = req.get("params") or {}
        if rid is None:  # notyfikacja (np. notifications/initialized) — bez odpowiedzi
            return None
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": params.get("protocolVersion") or _MCP_PROTOCOL_FALLBACK,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "roborent-crm", "version": "1.0.0"},
            }}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": rid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": rid, "result": {"tools": _mcp_tools_payload()}}
        if method == "tools/call":
            name = str(params.get("name") or "")
            args = params.get("arguments") or {}
            try:
                out, _action = _assistant_execute(name, dict(args), user)
                is_error = False
            except Exception as e:
                db.session.rollback()
                out = f'{{"error": "wyjątek: {type(e).__name__}"}}'
                is_error = True
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": out}], "isError": is_error,
            }}
        return {"jsonrpc": "2.0", "id": rid,
                "error": {"code": -32601, "message": f"nieznana metoda: {method}"}}

    if isinstance(payload, list):
        replies = [r for r in (handle(x) for x in payload if isinstance(x, dict)) if r]
        return (jsonify(replies), 200) if replies else ("", 202)
    reply = handle(payload)
    if reply is None:
        return "", 202
    return jsonify(reply)
