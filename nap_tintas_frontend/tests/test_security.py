"""Testes de segurança: autenticação do painel (Supabase Auth falso), validação e XSS.

Rodar na pasta do projeto:   python -m unittest discover -s tests -v
Não precisa de internet nem de chave real.
"""
import json
import re
import subprocess
import unittest
from pathlib import Path

from test_catalog import FakePostgREST, admin_client, english_tables, load_app

ROOT = Path(__file__).resolve().parent.parent
XSS = '<img src=x onerror=alert(1)>"\'<script>alert(1)</script>'
ADMIN_ROUTES = [
    ("get", "/api/admin/summary"), ("get", "/api/admin/products"), ("post", "/api/admin/products"),
    ("put", "/api/admin/products/1"), ("delete", "/api/admin/products/1"),
    ("post", "/api/admin/products/1/stock"), ("get", "/api/admin/catalog-check"),
    *[(m, f"/api/admin/{c}{suffix}") for c in ("orders", "purchase-orders", "shipments", "suppliers")
      for m, suffix in (("get", ""), ("post", ""), ("put", "/X"), ("patch", "/X"), ("delete", "/X"))],
]


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakePostgREST(english_tables())
        self.addCleanup(self.fake.close)
        self.mod = load_app({"PRODUCTS_SOURCE": "supabase", "SUPABASE_URL": self.fake.url, "SUPABASE_KEY": "k"})

    def login(self, client, email, password):
        return client.post("/api/admin/login", json={"email": email, "password": password})

    def test_todas_as_rotas_admin_negam_anonimo(self):
        anon = self.mod.app.test_client()
        for method, url in ADMIN_ROUTES:
            r = getattr(anon, method)(url, json={})
            self.assertEqual(r.status_code, 401, f"{method} {url}")
        for url in ("/admin", "/admin/", "/admin/qualquer"):
            self.assertIn(anon.get(url).status_code, (302, 404), url)
            if anon.get(url).status_code == 302:
                self.assertIn("/admin/login", anon.get(url).headers["Location"])

    def test_cookie_forjado_nao_entra(self):
        anon = self.mod.app.test_client()
        with anon.session_transaction() as sess:
            sess["admin"] = True  # assinado com a SECRET_KEY certa só porque o teste tem acesso a ela...
        self.assertEqual(anon.get("/api/admin/products").status_code, 200)  # sessão legítima do servidor vale
        other = self.mod.app.test_client()
        other.set_cookie("session", "eyJhZG1pbiI6dHJ1ZX0.xxxx.yyyy")  # cookie inventado, sem assinatura válida
        self.assertEqual(other.get("/api/admin/products").status_code, 401)

    def test_senha_errada_e_usuario_inexistente(self):
        c = self.mod.app.test_client()
        self.assertEqual(self.login(c, "admin@teste.com", "errada").status_code, 401)
        self.assertEqual(self.login(c, "ninguem@teste.com", "x").status_code, 401)
        self.assertEqual(c.get("/api/admin/products").status_code, 401)

    def test_autenticado_mas_sem_permissao_recebe_403(self):
        c = self.mod.app.test_client()
        r = self.login(c, "cliente@teste.com", "senha-cliente")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(c.get("/api/admin/products").status_code, 401)

    def test_admin_por_lista_ou_por_app_metadata(self):
        for email, senha in (("admin@teste.com", "senha-teste"), ("papel@teste.com", "senha-papel")):
            c = self.mod.app.test_client()
            self.assertEqual(self.login(c, email, senha).status_code, 200, email)
            self.assertEqual(c.get("/api/admin/products").status_code, 200, email)
        self.assertGreaterEqual(self.fake.auth_logouts, 2, "o token do Supabase não fica aberto")

    def test_logout_encerra_sessao(self):
        c = admin_client(self.mod)
        c.get("/admin/logout")
        self.assertEqual(c.get("/api/admin/products").status_code, 401)

    def test_corpo_de_login_invalido_nao_derruba(self):
        c = self.mod.app.test_client()
        for body in ([], "x", {"email": 1, "password": []}, {"email": "a" * 500, "password": "x"}, {}):
            self.assertEqual(c.post("/api/admin/login", json=body).status_code, 401, body)

    def test_login_bloqueia_apos_varias_tentativas(self):
        c = self.mod.app.test_client()
        codes = [self.login(c, "admin@teste.com", "x").status_code for _ in range(6)]
        self.assertEqual(codes[-1], 429)
        self.assertEqual(self.login(c, "admin@teste.com", "senha-teste").status_code, 429)

    def test_csrf_origem_externa_recusada(self):
        c = admin_client(self.mod)
        r = c.put("/api/admin/products/1", json={"price": 1}, headers={"Origin": "https://site-malicioso.example"})
        self.assertEqual(r.status_code, 403)
        ok = c.put("/api/admin/products/1", json={"price": 1}, headers={"Origin": "http://localhost"})
        self.assertEqual(ok.status_code, 200)

    def test_cookie_da_sessao_e_httponly_samesite(self):
        c = self.mod.app.test_client()
        r = self.login(c, "admin@teste.com", "senha-teste")
        cookie = r.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)

    def test_sem_config_do_supabase_o_painel_fica_trancado(self):
        auth = FakePostgREST({})
        self.addCleanup(auth.close)
        import tempfile
        f = Path(tempfile.mkdtemp()) / "p.json"
        f.write_text("[]")
        mod = load_app({"PRODUCTS_SOURCE": "json", "PRODUCTS_FILE": str(f)})
        c = mod.app.test_client()
        self.assertEqual(self.login(c, "admin@teste.com", "senha-teste").status_code, 503)
        self.assertEqual(c.get("/api/admin/products").status_code, 401)

    def test_senha_antiga_do_env_nao_vale_mais(self):
        mod = load_app({"PRODUCTS_SOURCE": "supabase", "SUPABASE_URL": self.fake.url, "SUPABASE_KEY": "k",
                        "ADMIN_PASSWORD": "senha-fixa-antiga"})
        c = mod.app.test_client()
        self.assertEqual(self.login(c, "admin@teste.com", "senha-fixa-antiga").status_code, 401)

    def test_cabecalhos_de_seguranca(self):
        r = self.mod.app.test_client().get("/")
        self.assertIn("script-src 'self'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakePostgREST(english_tables())
        self.addCleanup(self.fake.close)
        self.mod = load_app({"PRODUCTS_SOURCE": "supabase", "SUPABASE_URL": self.fake.url, "SUPABASE_KEY": "k"})
        self.c = admin_client(self.mod)
        self.base = {"name": "Tinta", "brand": "Marca", "category": "Parede", "price": 10, "stock": 1}

    def create(self, **extra):
        return self.c.post("/api/admin/products", json={**self.base, **extra})

    def test_imagem_com_esquema_perigoso_e_recusada(self):
        for bad in ("javascript:alert(1)", "data:text/html;base64,PHNjcmlwdD4=", "data:image/svg+xml;base64,PHN2Zz4=",
                    "//evil.example/x.png", 'https://x/a" onerror="alert(1)', "ftp://x/y.png"):
            self.assertEqual(self.create(image=bad).status_code, 400, bad)
        for good in ("/static/img/products/produto-1.svg", "https://cdn.example/x.png", "", "data:image/png;base64,iVBORw0KGgo="):
            self.assertEqual(self.create(image=good).status_code, 201, good)

    def test_limites_e_tipos(self):
        self.assertEqual(self.create(name="x" * 500).status_code, 400)
        self.assertEqual(self.create(name="   ").status_code, 400)
        self.assertEqual(self.create(icon='x" onclick="alert(1)').status_code, 400)
        self.assertEqual(self.create(tags={"a": 1}).status_code, 400)
        self.assertEqual(self.create(price=-1).status_code, 400)
        self.assertEqual(self.create(price="NaN").status_code, 400)
        self.assertEqual(self.c.put("/api/admin/products/1", json=[1, 2]).status_code, 400)
        self.assertEqual(self.c.post("/api/admin/orders", json=[1]).status_code, 400)

    def test_listas_sao_normalizadas(self):
        r = self.create(tags="a, b ,, c", surface=["Parede", "  ", "Teto"])
        self.assertEqual(r.status_code, 201, r.get_json())

    def test_pedido_recusa_nome_com_html_e_email_malformado(self):
        item = [{"id": 1, "quantity": 1}]
        good = {"name": "Maria", "email": "maria@teste.com", "document": "12345678909"}
        self.assertEqual(self.c.post("/api/payment", json={"items": item, "customer": {**good, "name": XSS}}).status_code, 400)
        self.assertEqual(self.c.post("/api/payment", json={"items": item, "customer": {**good, "email": "<x>@a.com"}}).status_code, 400)
        self.assertEqual(self.c.post("/api/payment", json={"items": [{"id": 1, "quantity": 100000}], "customer": good}).status_code, 400)
        self.assertEqual(self.c.post("/api/payment", json={"items": [{"id": 1, "quantity": True}], "customer": good}).status_code, 400)
        self.assertEqual(self.c.post("/api/payment", json={"items": item * 60, "customer": good}).status_code, 400)

    def test_ia_e_recomendador_validam_entrada(self):
        anon = self.mod.app.test_client()
        self.assertEqual(anon.post("/api/ai/chat", json={"message": ["x"]}).status_code, 400)
        self.assertEqual(anon.post("/api/ai/chat", json={"message": "x" * 5000}).status_code, 400)
        self.assertEqual(anon.post("/api/ai/chat", json={"message": "oi", "history": "x"}).status_code, 400)
        self.assertEqual(anon.post("/api/recommend", json={"problem": ["x"]}).status_code, 400)


class FrontendXssTests(unittest.TestCase):
    """Roda o JavaScript real do front (Node) com dados maliciosos e confere que nada vira HTML."""

    HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const root = process.argv[1];
const XSS = process.argv[2];
const load = f => fs.readFileSync(root + '/static/js/' + f, 'utf8');
function makeEl() {
  const el = { _html: '', textContent: '', value: '', hidden: false, dataset: {}, style: {}, classList: { toggle(){}, add(){}, remove(){} },
    addEventListener(){}, setAttribute(){}, closest(){ return null; }, querySelector(){ return null; }, querySelectorAll(){ return []; }, appendChild(){}, remove(){} };
  Object.defineProperty(el, 'innerHTML', { get() { return el._html; }, set(v) { el._html = String(v); } });
  return el;
}
const els = {};
const document = { getElementById: id => els[id] || (els[id] = makeEl()), addEventListener(){}, querySelectorAll: () => [], querySelector: () => makeEl(), createElement: makeEl };
const store = {};
const localStorage = { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; } };
const ctx = { document, localStorage, sessionStorage: localStorage, console, setInterval(){}, setTimeout(){}, fetch: async () => ({ ok: true, json: async () => ({}) }), location: {}, window: {} };
ctx.window = ctx; vm.createContext(ctx);
vm.runInContext(load('common.js'), ctx);
vm.runInContext(load('products.js'), ctx);
vm.runInContext(load('checkout.js'), ctx);
const out = {};
// --- catálogo ---
els['search-input'] = Object.assign(makeEl(), { value: '' });
for (const id of ['category-filter', 'finish-filter', 'brand-filter']) els[id] = makeEl();
vm.runInContext(`products = [{ id: ${JSON.stringify(XSS)}, name: ${JSON.stringify(XSS)}, brand: ${JSON.stringify(XSS)}, category: ${JSON.stringify(XSS)},
  finish: ${JSON.stringify(XSS)}, description: ${JSON.stringify(XSS)}, image: 'javascript:alert(1)', icon: ${JSON.stringify(XSS)},
  surface: [${JSON.stringify(XSS)}], environments: [${JSON.stringify(XSS)}], price: 10, stock: 3 }]; renderProducts();`, ctx);
out.products = els['product-grid'].innerHTML;
vm.runInContext(`products[0].image = 'https://x.example/a.png'; renderProducts();`, ctx);
out.productsImg = els['product-grid'].innerHTML;
// --- checkout ---
store['nap_tintas_cart'] = JSON.stringify([{ id: 1, name: XSS, price: 5, quantity: 2 }]);
vm.runInContext('renderCart()', ctx);
out.cart = els['cart-items'].innerHTML;
out.helpers = vm.runInContext(`[escapeHtml(${JSON.stringify(XSS)}), safeImageUrl('javascript:alert(1)'), safeImageUrl('/static/a.png'),
  safeImageUrl('//evil.com/a.png'), safeImageUrl('data:image/svg+xml;base64,AAAA'), safeIconName(${JSON.stringify(XSS)}), safeIconName('paint-roller')]`, ctx);
console.log(JSON.stringify(out));
"""

    @classmethod
    def setUpClass(cls):
        try:
            subprocess.run(["node", "--version"], capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError):
            raise unittest.SkipTest("Node.js não está instalado")

    def run_harness(self):
        r = subprocess.run(["node", "-e", self.HARNESS, str(ROOT), XSS], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    @staticmethod
    def parse(html):
        from html.parser import HTMLParser

        class P(HTMLParser):
            def __init__(self):
                super().__init__()
                self.tags, self.attrs = set(), set()

            def handle_starttag(self, tag, attrs):
                self.tags.add(tag)
                self.attrs.update(name.lower() for name, _ in attrs)

        p = P()
        p.feed(html)
        return p.tags, p.attrs

    def test_produto_malicioso_nao_vira_html(self):
        out = self.run_harness()
        for key in ("products", "productsImg", "cart"):
            html = out[key]
            tags, attrs = self.parse(html)
            self.assertNotIn("script", tags, key)
            self.assertFalse([a for a in attrs if a.startswith("on")], f"{key}: atributo on* injetado {attrs}")
            self.assertNotIn("<script", html, key)
            self.assertIn("&lt;script&gt;", html, key)
        self.assertNotIn("javascript:", out["products"])
        self.assertIn('src="https://x.example/a.png"', out["productsImg"])
        self.assertNotIn("onclick", out["products"])

    def test_helpers_de_seguranca(self):
        esc, js, rel, proto, svg, icon_bad, icon_ok = self.run_harness()["helpers"]
        self.assertNotIn("<", esc)
        self.assertEqual((js, proto, svg, icon_bad), ("", "", "", "palette"))
        self.assertEqual((rel, icon_ok), ("/static/a.png", "paint-roller"))

    def test_nenhum_js_usa_manipulador_inline_ou_innerhtml_sem_escape_em_dado_cru(self):
        for f in ("products.js", "checkout.js", "app.js", "common.js"):
            text = (ROOT / "static" / "js" / f).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\sonclick=|\sonerror=", f)
        for tpl in (ROOT / "templates").rglob("*.html"):
            self.assertNotRegex(tpl.read_text(encoding="utf-8"), r"\son(click|error|load)=", tpl.name)


if __name__ == "__main__":
    unittest.main()
