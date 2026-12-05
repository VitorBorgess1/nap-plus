import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
from flask import Flask, render_template, request, jsonify, session, redirect, url_for

# O .env da raiz tem prioridade; depois lemos o da IA-NAP, assim o site e a IA
# usam as mesmas credenciais do Supabase e o mesmo catálogo.
_BASE_DIR = Path(__file__).resolve().parent
load_dotenv(_BASE_DIR / ".env")
load_dotenv(_BASE_DIR / "IA-NAP" / ".env")

# Estes módulos leem variáveis de ambiente ao serem importados, por isso vêm depois do load_dotenv.
from catalog import CatalogError, create_catalog, to_list  # noqa: E402
import mercadopago_config as mp_config  # noqa: E402
import mercadopago_client  # noqa: E402
import estoque_reserva  # noqa: E402

app = Flask(__name__)


# ============================================================
# Configuração e login do painel admin
# ============================================================
# O login é validado no Supabase Auth pelo servidor. Pode entrar quem estiver em
# ADMIN_EMAILS ou tiver app_metadata.role = "admin" no Supabase.

_RAW_ADMIN_EMAILS = (os.environ.get("ADMIN_EMAILS") or "") + "," + (os.environ.get("ADMIN_EMAIL") or "")
ADMIN_EMAILS = {e.strip().lower() for e in _RAW_ADMIN_EMAILS.split(",") if e.strip()}
SUPABASE_AUTH_URL = re.sub(r"/rest/v1/?$", "", (os.environ.get("SUPABASE_URL") or "").strip().rstrip("/"))
SUPABASE_AUTH_KEY = os.environ.get("SUPABASE_KEY") or ""

app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,  # 2 MB, por causa da imagem do produto em base64
)

if not os.environ.get("SECRET_KEY"):
    print("[NAP+] AVISO: SECRET_KEY não definida. As sessões do painel caem a cada reinício.")
if os.environ.get("ADMIN_PASSWORD"):
    print("[NAP+] AVISO: ADMIN_PASSWORD não é mais usada. O login do painel agora é pelo Supabase Auth; remova-a do .env.")
if not (SUPABASE_AUTH_URL and SUPABASE_AUTH_KEY):
    print("[NAP+] AVISO: SUPABASE_URL/SUPABASE_KEY ausentes. O login do painel /admin ficará bloqueado.")

# Se o app rodar atrás de um proxy (nginx, Render...), NAP_TRUSTED_PROXIES diz quantos
# proxies existem para pegarmos o IP real do visitante. Localmente fica 0.
_NAP_TRUSTED_PROXIES = int(os.environ.get("NAP_TRUSTED_PROXIES", "0"))
if _NAP_TRUSTED_PROXIES > 0:
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=_NAP_TRUSTED_PROXIES)

_login_fails = {}  # ip -> horários das tentativas erradas
_login_lock = threading.Lock()
_LOGIN_MAX_FAILS, _LOGIN_WINDOW = 5, 300  # 5 erros a cada 5 minutos por IP


def _admin_logged_in():
    return bool(session.get("admin"))


def _is_authorized_admin(user):
    email = str(user.get("email") or "").strip().lower()
    role = (user.get("app_metadata") or {}).get("role")  # o usuário não consegue editar app_metadata
    return bool(email) and (email in ADMIN_EMAILS or role == "admin")


def _supabase_auth(path, body=None, token=None, method="POST"):
    headers = {
        "apikey": SUPABASE_AUTH_KEY,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {token or SUPABASE_AUTH_KEY}",
    }
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{SUPABASE_AUTH_URL}/auth/v1/{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as res:
        raw = res.read()
        return json.loads(raw) if raw else {}


@app.before_request
def _guard_admin():
    path = request.path
    if path in ("/admin/login", "/api/admin/login", "/admin/logout"):
        return None
    if path == "/admin" or path.startswith("/admin/") or path.startswith("/api/admin/"):
        if not _admin_logged_in():
            if path.startswith("/api/"):
                return jsonify({"error": "Faça login no painel para continuar."}), 401
            return redirect(url_for("admin_login"))
    return None


@app.before_request
def _csrf_origin_check():
    # Recusa alterações no painel vindas de outro site
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith(("/api/admin/", "/admin")):
        origin = request.headers.get("Origin")
        if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
            return jsonify({"error": "Origem não permitida."}), 403
    return None


@app.after_request
def _no_cache_for_api(response):
    # Preço e estoque mudam o tempo todo, então a API não fica em cache no navegador
    if request.path.startswith("/api/") or request.path.startswith("/admin"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.after_request
def _security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https:; font-src 'self' data:; connect-src 'self'; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
    )
    return response


# ============================================================
# Catálogo de produtos
# ============================================================
# PRODUCTS_SOURCE=supabase (padrão) usa o banco, o mesmo que a IA lê.
# PRODUCTS_SOURCE=json usa data/products.json, só para testar sem banco.
catalog = create_catalog(base_dir=_BASE_DIR)
print(f"[NAP+] Catálogo de produtos: {catalog.source}")


@app.errorhandler(CatalogError)
def _catalog_error(err):
    return jsonify({"success": False, "error": err.message, "message": err.message}), err.status


# ============================================================
# Dados do painel (pedidos, compras, envios e fornecedores)
# ============================================================
ADMIN_FILE = Path(os.environ.get("ADMIN_DATA_FILE") or (_BASE_DIR / "data" / "admin_data.json"))
ADMIN_FILE.parent.mkdir(parents=True, exist_ok=True)
_ADMIN_LOCK = threading.RLock()


def _save_json(path, data):
    # Grava num arquivo temporário e depois troca, para não corromper o JSON
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _load_json(path, default):
    if not path.exists():
        _save_json(path, default)
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


ADMIN_DATA = _load_json(ADMIN_FILE, {})
for _k in ("orders", "purchase_orders", "shipments", "suppliers"):
    ADMIN_DATA.setdefault(_k, [])


def _persist_admin():
    with _ADMIN_LOCK:
        _save_json(ADMIN_FILE, ADMIN_DATA)


def _next_id(prefix, items):
    nums = []
    for item in items:
        m = re.search(r"(\d+)$", str(item.get("id", "")))
        if m:
            nums.append(int(m.group(1)))
    return f"{prefix}-{(max(nums) if nums else 0) + 1:04d}"


estoque = estoque_reserva.ReservaDeEstoque(ADMIN_DATA, _ADMIN_LOCK, _persist_admin, catalog)


# ============================================================
# Painel admin: login e páginas
# ============================================================
@app.get("/admin/login")
def admin_login():
    if _admin_logged_in():
        return redirect(url_for("admin"))
    return render_template("admin_login.html")


@app.post("/api/admin/login")
def admin_login_api():
    if not (SUPABASE_AUTH_URL and SUPABASE_AUTH_KEY):
        return jsonify({"error": "Painel bloqueado: configure SUPABASE_URL e SUPABASE_KEY no .env e reinicie o servidor."}), 503

    ip = request.remote_addr or "unknown"
    now = time.monotonic()
    with _login_lock:
        recent = [t for t in _login_fails.get(ip, []) if now - t < _LOGIN_WINDOW]
        _login_fails[ip] = recent
        if len(recent) >= _LOGIN_MAX_FAILS:
            return jsonify({"error": "Muitas tentativas. Aguarde alguns minutos e tente de novo."}), 429

    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    email, password = data.get("email"), data.get("password")

    def fail(msg, code):
        with _login_lock:
            _login_fails.setdefault(ip, []).append(now)
        return jsonify({"error": msg}), code

    if (not isinstance(email, str) or not isinstance(password, str) or not email.strip() or not password
            or len(email) > 254 or len(password) > 256):
        return fail("E-mail ou senha incorretos.", 401)

    try:
        auth = _supabase_auth("token?grant_type=password", {"email": email.strip(), "password": password})
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 422):
            return fail("E-mail ou senha incorretos.", 401)
        if e.code == 429:
            return jsonify({"error": "Muitas tentativas no serviço de login. Aguarde e tente de novo."}), 429
        print(f"[NAP+] Supabase Auth respondeu {e.code} no login do painel.")
        return jsonify({"error": "Serviço de login indisponível. Confira a configuração do Supabase Auth."}), 502
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return jsonify({"error": "Não foi possível falar com o serviço de login (Supabase Auth)."}), 503

    user = auth.get("user") if isinstance(auth, dict) else None
    token = auth.get("access_token") if isinstance(auth, dict) else None
    if token:
        # Só precisamos confirmar quem é; o token do Supabase não é guardado
        try:
            _supabase_auth("logout?scope=local", token=token)
        except Exception:
            pass

    if not isinstance(user, dict) or not user.get("id"):
        return fail("E-mail ou senha incorretos.", 401)
    if not _is_authorized_admin(user):
        return fail("Esta conta não tem permissão de administrador.", 403)

    with _login_lock:
        _login_fails.pop(ip, None)
    session.clear()
    session["admin"] = {"id": str(user["id"]), "email": str(user.get("email") or "")}
    session.permanent = True
    return jsonify({"success": True})


@app.get("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("admin_login"))


@app.get("/admin")
def admin():
    return render_template("admin.html")


@app.get("/api/admin/summary")
def admin_summary():
    products = catalog.list_all()
    orders = ADMIN_DATA["orders"]
    return jsonify({
        "products": len(products),
        "stock_units": sum(int(p.get("stock", 0)) for p in products),
        "stock_value": round(sum(float(p.get("stock", 0)) * float(p.get("price", 0)) for p in products), 2),
        "low_stock": sum(1 for p in products if int(p.get("stock", 0)) <= 10),
        "pending_orders": sum(1 for o in orders if o.get("status") in ("Pago", "Separando", "Pronto para envio")),
        "shipments_in_transit": sum(1 for s in ADMIN_DATA["shipments"] if s.get("status") == "Em trânsito"),
        "open_purchase_orders": sum(1 for o in ADMIN_DATA["purchase_orders"]
                                    if o.get("status") not in ("Recebida", "Cancelada")),
        "sales": round(sum(float(o.get("total", 0)) for o in orders
                           if o.get("status") not in ("Cancelado", "Aguardando pagamento")), 2),
    })


@app.get("/api/admin/catalog-check")
def admin_catalog_check():
    # Mostra o que vem do banco e por que cada produto aparece ou não na loja
    try:
        return jsonify(catalog.diagnose())
    except CatalogError as e:
        return jsonify({"error": str(e)}), e.status


# ============================================================
# Painel admin: validação e CRUD de produtos
# ============================================================
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ICON_RE = re.compile(r"^[a-z0-9-]{1,40}$")
_IMG_DATA_RE = re.compile(r"^data:image/(png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=]+$")
_TEXT_LIMITS = {"name": 120, "brand": 80, "category": 60, "finish": 60, "coverage": 120, "description": 1500}
_TEXT_LABELS = {"name": "Nome", "brand": "Marca", "category": "Categoria", "finish": "Acabamento",
                "coverage": "Rendimento", "description": "Descrição"}


def _num(value, cast, field):
    """Converte o valor para número. Retorna (valor, None) ou (None, mensagem de erro)."""
    try:
        return cast(value), None
    except (TypeError, ValueError):
        return None, f"Valor inválido em {field}."


def _clean_text(value, limit, label):
    text = _CTRL_RE.sub("", str(value if value is not None else "")).strip()
    if len(text) > limit:
        return None, f"{label} muito longo (máximo {limit} caracteres)."
    return text, None


def _clean_image(value):
    """Aceita caminho interno (/static/...), URL http(s) ou imagem em base64 (sem SVG)."""
    img = str(value if value is not None else "").strip()
    if not img:
        return "", None
    if len(img) > 700_000:
        return None, "Imagem grande demais."
    if img.startswith("data:"):
        return (img, None) if _IMG_DATA_RE.match(img) else (None, "Formato de imagem inválido.")
    if re.search(r"[\s\"'<>\\]", img) or len(img) > 2000:
        return None, "URL da imagem inválida."
    if img.startswith("/") and not img.startswith("//"):
        return img, None
    parsed = urlparse(img)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return img, None
    return None, "A imagem deve ser um endereço http(s) ou um arquivo enviado."


def _product_payload(data, partial):
    """Valida os dados do produto enviados pelo painel. Retorna (dados, erro)."""
    if not isinstance(data, dict):
        return None, "Corpo da requisição inválido."
    out = {}

    for key, limit in _TEXT_LIMITS.items():
        if key in data:
            out[key], err = _clean_text(data[key], limit, _TEXT_LABELS[key])
            if err:
                return None, err
    for key in ("name", "brand", "category"):
        if key in out and not out[key]:
            return None, f"{_TEXT_LABELS[key]} não pode ficar vazio."

    if "icon" in data:
        icon = str(data["icon"] if data["icon"] is not None else "").strip()
        if icon and not _ICON_RE.match(icon):
            return None, "Ícone inválido."
        out["icon"] = icon

    if "image" in data:
        out["image"], err = _clean_image(data["image"])
        if err:
            return None, err

    for key in ("surface", "environments", "purposes", "tags"):
        if key not in data:
            continue
        raw = data[key]
        if (not isinstance(raw, (list, str))
                or (isinstance(raw, str) and len(raw) > 1000)
                or (isinstance(raw, list) and len(raw) > 50)):
            return None, f"Valor inválido em {key}."
        items = []
        for item in to_list(raw):
            clean, err = _clean_text(item, 60, key)
            if err:
                return None, err
            if clean:
                items.append(clean)
        out[key] = items[:20]

    if "price" in data:
        out["price"], err = _num(data["price"], float, "preço")
        if err or not (0 <= out["price"] < 1e9):
            return None, err or "Preço inválido."

    if "stock" in data:
        out["stock"], err = _num(data["stock"], int, "estoque")
        if err:
            return None, err
        out["stock"] = min(max(0, out["stock"]), 10_000_000)

    if not partial:
        out.setdefault("finish", "Fosco")
        out.setdefault("icon", "paint-roller")
    return out, None


@app.get("/api/admin/products")
def admin_products():
    # Lista todos os produtos ativos, inclusive os sem estoque
    return jsonify(catalog.list_all(fresh=True))


@app.post("/api/admin/products")
def admin_create_product():
    data = request.get_json(silent=True)
    required = ["name", "brand", "category", "price", "stock"]
    if not isinstance(data, dict) or any(str(data.get(k, "")).strip() == "" for k in required):
        return jsonify({"error": "Preencha nome, marca, categoria, preço e estoque."}), 400
    payload, err = _product_payload(data, partial=False)
    if err:
        return jsonify({"error": err}), 400
    return jsonify(catalog.create(payload)), 201


@app.put("/api/admin/products/<product_id>")
def admin_update_product(product_id):
    payload, err = _product_payload(request.get_json(silent=True), partial=True)
    if err:
        return jsonify({"error": err}), 400
    product = catalog.update(product_id, payload)
    if not product:
        return jsonify({"error": "Produto não encontrado."}), 404
    return jsonify(product)


@app.post("/api/admin/products/<product_id>/stock")
def admin_adjust_stock(product_id):
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    delta, err = _num(data.get("delta", 0), int, "delta")
    if err or abs(delta) > 10_000_000:
        return jsonify({"error": err or "Valor inválido em delta."}), 400
    product = catalog.get(product_id, fresh=True)
    if not product:
        return jsonify({"error": "Produto não encontrado."}), 404
    return jsonify(catalog.update(product_id, {"stock": max(0, product["stock"] + delta)}))


@app.delete("/api/admin/products/<product_id>")
def admin_delete_product(product_id):
    if not catalog.delete(product_id):
        return jsonify({"error": "Produto não encontrado."}), 404
    return jsonify({"success": True})


# ============================================================
# Painel admin: pedidos, ordens de compra, envios e fornecedores
# ============================================================
# As quatro coleções usam as mesmas rotas:
#   GET    /api/admin/<colecao>         lista
#   POST   /api/admin/<colecao>         cria
#   PUT    /api/admin/<colecao>/<id>    altera os campos enviados
#   DELETE /api/admin/<colecao>/<id>    apaga
# Ficam salvas em data/admin_data.json. Produtos ficam no Supabase.
_TEXT, _INT, _MONEY = "text", "int", "money"
COLLECTIONS = {
    "orders": {
        "key": "orders", "prefix": "PED", "required": ["customer"],
        "statuses": ["Aguardando pagamento", "Pago", "Separando", "Pronto para envio", "Enviado", "Cancelado"],
        "fields": {"customer": _TEXT, "email": _TEXT, "date": _TEXT, "items": _INT, "total": _MONEY,
                   "payment": _TEXT, "status": _TEXT},
    },
    "purchase-orders": {
        "key": "purchase_orders", "prefix": "OC", "required": ["supplier"],
        "statuses": ["Rascunho", "Enviada", "Em trânsito", "Recebida", "Cancelada"],
        "fields": {"supplier": _TEXT, "date": _TEXT, "delivery": _TEXT, "items": _INT,
                   "total": _MONEY, "status": _TEXT},
    },
    "shipments": {
        "key": "shipments", "prefix": "ENV", "required": ["order"],
        "statuses": ["Preparando", "Enviado", "Em trânsito", "Entregue", "Devolvido"],
        "fields": {"order": _TEXT, "carrier": _TEXT, "tracking": _TEXT, "sent_at": _TEXT, "status": _TEXT},
    },
    "suppliers": {
        "key": "suppliers", "prefix": "FOR", "required": ["name"], "statuses": None,
        "fields": {"name": _TEXT, "contact": _TEXT, "email": _TEXT, "phone": _TEXT, "lead": _INT},
    },
}


def _clean_row(cfg, data, partial):
    if not isinstance(data, dict):
        return None, "Corpo da requisição inválido."
    out = {}
    for field, kind in cfg["fields"].items():
        if field not in data:
            continue
        value = data[field]
        if kind == _TEXT:
            out[field] = _CTRL_RE.sub("", str(value if value is not None else "")).strip()[:200]
        else:
            num, err = _num(value if value not in (None, "") else 0, int if kind == _INT else float, field)
            if err or num < 0:
                return None, err or f"Valor inválido em {field}."
            out[field] = round(num, 2) if kind == _MONEY else num

    if not partial and any(not out.get(f) for f in cfg["required"]):
        return None, "Preencha os campos obrigatórios."
    if partial and any(f in out and not out[f] for f in cfg["required"]):
        return None, "Preencha os campos obrigatórios."
    if cfg["statuses"] and "status" in out and out["status"] not in cfg["statuses"]:
        return None, "Status inválido."
    return out, None


def _fill_sent_at(name, row):
    if name == "shipments" and row.get("status") in ("Enviado", "Em trânsito") and not row.get("sent_at"):
        row["sent_at"] = datetime.now().strftime("%Y-%m-%d")


def _register_collection(url, cfg):
    name = cfg["key"]

    def rows():
        return ADMIN_DATA[name]

    def list_rows():
        return jsonify(rows())

    def create_row():
        data, err = _clean_row(cfg, request.get_json(silent=True), partial=False)
        if err:
            return jsonify({"error": err}), 400
        with _ADMIN_LOCK:
            row = {"id": _next_id(cfg["prefix"], rows()), **data}
            if cfg["statuses"]:
                row.setdefault("status", cfg["statuses"][0])
            if name in ("orders", "purchase_orders"):
                row.setdefault("date", datetime.now().strftime("%Y-%m-%d"))
            _fill_sent_at(name, row)
            rows().insert(0, row)
            _persist_admin()
        return jsonify(row), 201

    def update_row(row_id):
        data, err = _clean_row(cfg, request.get_json(silent=True), partial=True)
        if err:
            return jsonify({"error": err}), 400
        with _ADMIN_LOCK:
            row = next((r for r in rows() if str(r.get("id")) == row_id), None)
            if not row:
                return jsonify({"error": "Registro não encontrado."}), 404
            row.update(data)
            _fill_sent_at(name, row)
            _persist_admin()
        return jsonify(row)

    def delete_row(row_id):
        with _ADMIN_LOCK:
            kept = [r for r in rows() if str(r.get("id")) != row_id]
            if len(kept) == len(rows()):
                return jsonify({"error": "Registro não encontrado."}), 404
            ADMIN_DATA[name] = kept
            _persist_admin()
        return jsonify({"success": True})

    routes = (
        (list_rows, "", ["GET"]),
        (create_row, "", ["POST"]),
        (update_row, "/<row_id>", ["PUT", "PATCH"]),
        (delete_row, "/<row_id>", ["DELETE"]),
    )
    for fn, suffix, methods in routes:
        app.add_url_rule(f"/api/admin/{url}{suffix}", endpoint=f"admin_{name}_{fn.__name__}",
                         view_func=fn, methods=methods)


for _url, _cfg in COLLECTIONS.items():
    _register_collection(_url, _cfg)


# ============================================================
# Páginas da loja
# ============================================================
@app.get("/")
def home():
    return render_template("index.html")


@app.get("/produtos")
def produtos():
    return render_template("products.html")


@app.get("/checkout")
def checkout():
    return render_template("checkout.html")


@app.get("/login")
def login():
    # Por enquanto só a tela; o login do cliente ainda não tem backend
    return render_template("login.html")


@app.get("/pagamento/retorno")
def pagamento_retorno():
    # Tela de aviso depois do checkout. O pagamento só é confirmado pelo webhook.
    status = request.args.get("status", "")
    return render_template("pagamento_retorno.html", status=status)


# ============================================================
# API de produtos
# ============================================================
def _com_estoque_disponivel(product):
    # Troca o estoque total pelo que ainda pode ser vendido (sem as reservas).
    # O campo continua "stock" para o front não precisar mudar.
    produto = dict(product)
    produto["stock"] = estoque.estoque_disponivel(produto["id"], produto["stock"])
    return produto


@app.get("/api/products")
def api_products():
    produtos = [_com_estoque_disponivel(p) for p in catalog.list_all()]
    return jsonify([p for p in produtos if p["stock"] > 0])


@app.get("/api/products/<product_id>")
def api_product(product_id):
    product = catalog.get(product_id)
    if not product:
        return jsonify({"error": "Produto não encontrado"}), 404
    return jsonify(_com_estoque_disponivel(product))


# ============================================================
# Recomendação por palavras-chave (a conversa com IA fica em /api/ai/chat)
# ============================================================
RECOMMEND_KEYWORDS = {
    "umidade": ["tratamento", "impermeabilizante", "parede"],
    "mofo": ["tratamento", "impermeabilizante", "parede"],
    "parede": ["parede"],
    "sala": ["parede"],
    "quarto": ["parede"],
    "externa": ["parede"],
    "externo": ["parede"],
    "piso": ["piso"],
    "chão": ["piso"],
    "madeira": ["madeira e metal"],
    "metal": ["madeira e metal"],
    "portão": ["madeira e metal"],
    "ferro": ["madeira e metal"],
    "spray": ["multiuso"],
    "objeto": ["multiuso"],
}


@app.post("/api/recommend")
def recommend():
    data = request.get_json(silent=True) or {}
    problem = data.get("problem", "") if isinstance(data, dict) else ""
    problem = (problem if isinstance(problem, str) else "").strip().lower()[:500]

    if not problem:
        return jsonify({
            "message": "Descreva o ambiente, problema ou ocasião para receber recomendações.",
            "recommendations": [],
        }), 400

    categories = set()
    for word, matches in RECOMMEND_KEYWORDS.items():
        if word in problem:
            categories.update(matches)
    if not categories:
        categories.add("parede")  # padrão quando nenhuma palavra é reconhecida

    recommendations = [
        p for p in catalog.list_all()
        if p["stock"] > 0 and p["category"].lower() in categories
    ]
    recommendations.sort(key=lambda p: p["price"])

    return jsonify({
        "message": "Recomendações para o que você descreveu.",
        "recommendations": recommendations[:4],
    })


# ============================================================
# Chat com a IA (repassa para o serviço Node em IA-NAP/)
# ============================================================
# A chave do Gemini fica só no serviço Node, nunca passa pelo Flask nem pelo navegador.
NAP_AI_URL = os.environ.get("NAP_AI_URL", "http://127.0.0.1:3001/api/chat")

# Limite de mensagens por IP por minuto, para não estourar a cota do Gemini
NAP_AI_RATE_LIMIT_PER_MIN = int(os.environ.get("NAP_AI_RATE_LIMIT_PER_MIN", "20"))
_ai_hits = {}  # ip -> horários dos pedidos no último minuto
_ai_hits_lock = threading.Lock()


def _ai_rate_limit_check(ip):
    """Retorna 0 se o pedido pode passar, ou quantos segundos o IP precisa esperar."""
    now = time.monotonic()
    with _ai_hits_lock:
        # Remove IPs antigos para o dicionário não crescer sem limite
        if len(_ai_hits) > 1000:
            for k in [k for k, v in _ai_hits.items() if not v or now - v[-1] >= 60]:
                del _ai_hits[k]
        recent = [t for t in _ai_hits.get(ip, []) if now - t < 60]
        if len(recent) >= NAP_AI_RATE_LIMIT_PER_MIN:
            _ai_hits[ip] = recent
            return max(1, int(60 - (now - recent[0])) + 1)
        recent.append(now)
        _ai_hits[ip] = recent
        return 0


@app.post("/api/ai/chat")
def ai_chat():
    client_ip = request.remote_addr or "unknown"

    wait = _ai_rate_limit_check(client_ip)
    if wait:
        resp = jsonify({"message": "Muitas mensagens em pouco tempo. Aguarde um instante e tente novamente."})
        resp.status_code = 429
        resp.headers["Retry-After"] = str(wait)
        return resp

    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    message = data.get("message", "")
    history = data.get("history", [])
    if not isinstance(message, str) or len(message) > 2000:
        return jsonify({"message": "Mensagem inválida ou longa demais."}), 400
    if not isinstance(history, list):
        return jsonify({"message": "Histórico inválido."}), 400
    history = [
        {"role": h["role"], "text": h["text"][:2000]}
        for h in history[-20:]
        if isinstance(h, dict) and h.get("role") in ("user", "assistant") and isinstance(h.get("text"), str)
    ]

    req = urllib.request.Request(
        NAP_AI_URL,
        data=json.dumps({"message": message, "history": history}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Forwarded-For": client_ip,  # o Node só aceita esse cabeçalho vindo do localhost
        },
        method="POST",
    )
    try:
        # Timeout alto porque a IA faz duas chamadas ao Gemini
        with urllib.request.urlopen(req, timeout=90) as response:
            return jsonify(json.loads(response.read())), response.status
    except urllib.error.HTTPError as e:
        try:
            return jsonify(json.loads(e.read())), e.code
        except Exception:
            return jsonify({"message": "A assistente inteligente está indisponível no momento."}), e.code
    except urllib.error.URLError:
        return jsonify({
            "message": "A assistente inteligente está offline no momento. "
                       "Verifique se o serviço IA-NAP está rodando (veja IA-NAP/README.md)."
        }), 503
    except TimeoutError:
        return jsonify({"message": "A assistente demorou demais para responder. Tente novamente em instantes."}), 504
    except Exception as e:
        print("[Flask] Erro ao falar com a IA-NAP:", repr(e))
        return jsonify({"message": "A assistente inteligente está indisponível no momento."}), 502


# ============================================================
# Checkout e pagamento (Mercado Pago)
# ============================================================
# O pedido confere o estoque disponível e reserva as unidades por um tempo
# (ver estoque_reserva.py). O estoque só é debitado quando o pagamento é confirmado.
# O CPF/CNPJ é validado mas não é salvo.
_ORDER_LOCK = threading.Lock()  # evita que dois pedidos vendam o mesmo estoque
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,200}\.[A-Za-z]{2,}$")
_MAX_CART_LINES, _MAX_LINE_QTY = 50, 1000


@app.post("/api/payment")
def payment():
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    items = data.get("items", [])
    customer = data.get("customer", {}) if isinstance(data.get("customer"), dict) else {}

    if not isinstance(items, list) or not items:
        return jsonify({"success": False, "message": "Carrinho vazio."}), 400
    if len(items) > _MAX_CART_LINES:
        return jsonify({"success": False, "message": "Itens demais no carrinho."}), 400

    name = _CTRL_RE.sub("", str(customer.get("name", ""))).strip()[:120]
    email = str(customer.get("email", "")).strip()[:120]
    doc_digits = re.sub(r"\D", "", str(customer.get("document", "")))
    if not name or re.search(r"[<>]", name) or not _EMAIL_RE.match(email) or len(doc_digits) not in (11, 14):
        return jsonify({"success": False, "message": "Informe nome, e-mail e CPF/CNPJ válidos."}), 400

    # Soma as quantidades quando o mesmo produto aparece mais de uma vez
    wanted = {}
    for item in items:
        if not isinstance(item, dict):
            return jsonify({"success": False, "message": "Item inválido."}), 400
        try:
            quantity = int(item.get("quantity", 1))
        except (TypeError, ValueError):
            return jsonify({"success": False, "message": "Quantidade inválida."}), 400
        if isinstance(item.get("quantity"), bool) or not 1 <= quantity <= _MAX_LINE_QTY:
            return jsonify({"success": False, "message": "Quantidade inválida."}), 400
        key = str(item.get("id"))[:100]
        wanted[key] = wanted.get(key, 0) + quantity

    with _ORDER_LOCK:
        by_id = {str(p["id"]): p for p in catalog.list_all(fresh=True)}
        lines, total = [], 0.0
        for pid, quantity in wanted.items():
            product = by_id.get(pid)
            if not product:
                return jsonify({"success": False, "message": f"Produto {pid} não encontrado."}), 400
            disponivel = estoque.estoque_disponivel(product["id"], product["stock"])
            if quantity > disponivel:
                return jsonify({"success": False, "message": f"Estoque insuficiente para {product['name']}."}), 400
            subtotal = round(product["price"] * quantity, 2)
            total += subtotal
            lines.append({"id": product["id"], "name": product["name"], "quantity": quantity, "subtotal": subtotal})

        order = {
            "id": _next_id("PED", ADMIN_DATA["orders"]),
            "customer": name,
            "email": email,
            "date": datetime.now().strftime("%Y-%m-%d"),
            "total": round(total, 2),
            "status": "Aguardando pagamento",
            "items": sum(line["quantity"] for line in lines),
            "payment": "A combinar",
            "lines": lines,
        }
        estoque.reservar_estoque_pedido(order)

    order_summary = {"id": order["id"], "customer": {"name": name, "email": email},
                     "items": lines, "total": order["total"]}

    # Sem Mercado Pago configurado, o pedido fica reservado e o pagamento é combinado depois
    if not mp_config.MP_CONFIGURED:
        return jsonify({
            "success": True,
            "status": "pending",
            "message": "Pedido recebido! Ele fica aguardando a confirmação do pagamento.",
            "order": order_summary,
        })

    try:
        resultado = mercadopago_client.criar_order(
            api_base_url=mp_config.MP_API_BASE_URL,
            access_token=mp_config.MP_ACCESS_TOKEN,
            external_reference=order["id"],
            payer_email=email,
            lines=lines,
            success_url=mp_config.return_url(),
            failure_url=mp_config.return_url(),
            pending_url=mp_config.return_url(),
        )
    except mercadopago_client.MercadoPagoError as e:
        # O pagamento nem começou, então devolve o estoque reservado
        estoque.liberar_reserva_pedido(order["id"], motivo="Erro ao iniciar pagamento")
        print(f"[NAP+] Mercado Pago: {e}")
        return jsonify({"success": False, "message": "Não foi possível iniciar o pagamento. Tente novamente."}), 502

    order["mp_order_id"] = resultado["id"]
    order["payment"] = "Mercado Pago"
    _persist_admin()

    return jsonify({
        "success": True,
        "status": "redirect",
        "message": "Pedido recebido! Você será redirecionado para o pagamento.",
        "checkout_url": resultado["checkout_url"],
        "order": order_summary,
    })


@app.post(mp_config.MP_WEBHOOK_PATH)
def mercadopago_webhook():
    data_id = request.args.get("data.id", "")
    assinatura_valida = mercadopago_client.validar_assinatura_webhook(
        x_signature=request.headers.get("X-Signature", ""),
        x_request_id=request.headers.get("X-Request-Id", ""),
        data_id=data_id,
        secret=mp_config.MP_WEBHOOK_SECRET,
    )
    if not assinatura_valida:
        print("[NAP+] Webhook Mercado Pago: assinatura inválida, notificação ignorada.")
        return "", 401

    corpo = request.get_json(silent=True) or {}
    if corpo.get("type") != "order":
        return "", 200  # outros tipos de evento são ignorados

    order_id_mp = (corpo.get("data") or {}).get("id") or data_id
    if not order_id_mp:
        return "", 200

    # Não confiamos no corpo da notificação: consultamos o status direto na API
    try:
        order_info = mercadopago_client.consultar_order(
            api_base_url=mp_config.MP_API_BASE_URL,
            access_token=mp_config.MP_ACCESS_TOKEN,
            order_id=order_id_mp,
        )
    except mercadopago_client.MercadoPagoError as e:
        print(f"[NAP+] Webhook Mercado Pago: erro ao consultar order: {e}")
        return "", 500  # com 500 o Mercado Pago tenta de novo mais tarde

    nosso_pedido_id = order_info.get("external_reference")
    status_mp = order_info.get("status")
    if not nosso_pedido_id:
        print(f"[NAP+] Webhook Mercado Pago: order {order_id_mp} sem external_reference.")
        return "", 200

    try:
        if status_mp == "processed":
            estoque.confirmar_pagamento_pedido(nosso_pedido_id)
        elif status_mp in ("failed", "canceled"):
            estoque.liberar_reserva_pedido(nosso_pedido_id, motivo=f"Pagamento {status_mp} (Mercado Pago)")
        # Os outros status ainda não são finais; esperamos a próxima notificação
    except ValueError as e:
        print(f"[NAP+] Webhook Mercado Pago: {e}")

    return "", 200


if __name__ == "__main__":
    # O debug do Werkzeug só liga com FLASK_DEBUG=1
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
