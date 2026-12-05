/* Funções usadas em todas as páginas (carregado no base.html) */

const CART_KEY = "nap_tintas_cart";

/* ---------- Carrinho (localStorage) ---------- */

function getCart() {
    return JSON.parse(localStorage.getItem(CART_KEY) || "[]");
}

function saveCart(cart) {
    localStorage.setItem(CART_KEY, JSON.stringify(cart));
}

function updateCartCount() {
    const count = getCart().reduce((sum, item) => sum + item.quantity, 0);
    document.querySelectorAll("#cart-count").forEach(el => {
        el.textContent = count;
    });
}

function addToCart(product) {
    const cart = getCart();
    // O id pode ser número ou texto (uuid) conforme a origem (catálogo ou IA): compara sempre como texto,
    // senão o mesmo produto viraria duas linhas no carrinho.
    const existing = cart.find(item => String(item.id) === String(product.id));

    if (existing) {
        existing.quantity += 1;
    } else {
        cart.push({
            id: product.id,
            name: product.name,
            price: product.price,
            quantity: 1
        });
    }

    saveCart(cart);
    updateCartCount();
}

/* ---------- Moeda ---------- */

function money(value) {
    return value.toLocaleString("pt-BR", {
        style: "currency",
        currency: "BRL"
    });
}

/* ---------- Segurança ----------
   Qualquer texto colocado com innerHTML passa por escapeHtml().
   URLs de imagem passam por safeImageUrl(). */

function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, c => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
}

// Aceita caminho interno, http(s) ou data:image (sem SVG). O resto vira "".
function safeImageUrl(value) {
    const url = String(value ?? "").trim();
    if (/^data:image\/(png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=]+$/.test(url)) return url;
    if (/[\s"'<>\\]/.test(url)) return "";
    if (url.startsWith("/") && !url.startsWith("//")) return url;
    return /^https?:\/\/[^/]/i.test(url) ? url : "";
}

// Nome de ícone: letras minúsculas, números e hífen
function safeIconName(value, fallback = "palette") {
    const name = String(value ?? "");
    return /^[a-z0-9-]{1,40}$/.test(name) ? name : fallback;
}

/* ---------- Ícones (Lucide) ----------
   Sprite em templates/partials/_icons.html.
   JS: icon("check")   |   HTML: {{ icon('check') }} */

const icon = name =>
    `<svg class="icon" aria-hidden="true"><use href="#i-${name}"></use></svg>`;

/* ---------- Sessão do cliente ----------
   Por enquanto o login do cliente fica só no navegador
   (localStorage com "Lembrar acesso", senão sessionStorage). */

const CUSTOMER_KEY = "nap_tintas_customer";

function getCustomer() {
    try {
        return JSON.parse(
            sessionStorage.getItem(CUSTOMER_KEY) ||
            localStorage.getItem(CUSTOMER_KEY) ||
            "null"
        );
    } catch {
        return null;
    }
}

function saveCustomer(customer, remember = false) {
    sessionStorage.removeItem(CUSTOMER_KEY);
    localStorage.removeItem(CUSTOMER_KEY);
    (remember ? localStorage : sessionStorage)
        .setItem(CUSTOMER_KEY, JSON.stringify(customer));
}

function logoutCustomer() {
    sessionStorage.removeItem(CUSTOMER_KEY);
    localStorage.removeItem(CUSTOMER_KEY);
    updateAccountLink();
}

function updateAccountLink() {
    const link = document.getElementById("account-link");
    const menu = document.getElementById("account-menu");
    if (!link || !menu) return;

    const customer = getCustomer();
    link.hidden = Boolean(customer);
    menu.hidden = !customer;

    if (customer) {
        const name = customer.name || customer.email;
        const avatar = document.getElementById("account-avatar");
        avatar.textContent = name.charAt(0).toUpperCase();
        avatar.title = `Olá, ${name}`;
        avatar.setAttribute("aria-label", `Conectado como ${name}`);
    }
}

document.addEventListener("DOMContentLoaded", () => {
    updateCartCount();
    updateAccountLink();

    const logout = document.getElementById("logout-button");
    if (logout) logout.addEventListener("click", logoutCustomer);
});

/* ---------- Menu mobile ---------- */
document.addEventListener("DOMContentLoaded", () => {
    const toggle = document.getElementById("nav-toggle");
    const nav = document.getElementById("main-nav");
    if (!toggle || !nav) return;
    const setOpen = open => {
        nav.classList.toggle("open", open);
        toggle.setAttribute("aria-expanded", open);
        toggle.setAttribute("aria-label", open ? "Fechar menu" : "Abrir menu");
    };
    toggle.addEventListener("click", () => setOpen(!nav.classList.contains("open")));
    nav.querySelectorAll("a[href]").forEach(a => a.addEventListener("click", () => setOpen(false)));
    document.addEventListener("keydown", e => { if (e.key === "Escape") setOpen(false); });
});