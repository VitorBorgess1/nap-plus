/* ============================================================
   PRODUCTS.JS — página de catálogo
   Depende de common.js (money, addToCart, icon...)
   ============================================================ */

let products = [];

function handleProductImageError(img) {
    const frame = img.closest(".product-image-frame");
    if (!frame) return;
    frame.innerHTML = `<div class="product-image-placeholder"><span>${icon(safeIconName(img.dataset.icon))}</span></div>`;
}

// Imagem que falha ao carregar vira o ícone do produto (o evento "error" não borbulha: usa captura).
document.addEventListener("error", event => {
    const img = event.target;
    if (img && img.tagName === "IMG" && img.closest(".product-image-frame")) handleProductImageError(img);
}, true);

function normalize(value) {
    return (value || "").toString().normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function productSearchText(product) {
    return normalize([
        product.name, product.brand, product.category, product.finish,
        product.description, product.surface, product.environments,
        product.purposes, product.tags
    ].flat().join(" "));
}

function matchesSearch(product, search) {
    if (!search) return true;
    const terms = normalize(search).split(/\s+/).filter(Boolean);
    const text = productSearchText(product);
    return terms.every(term => text.includes(term));
}

function renderProducts() {
    const grid = document.getElementById("product-grid");
    const search = document.getElementById("search-input").value;
    const category = document.getElementById("category-filter").value;
    const finish = document.getElementById("finish-filter").value;
    const brand = document.getElementById("brand-filter").value;

    const filtered = products.filter(product => matchesSearch(product, search) && (!category || product.category === category) && (!finish || product.finish === finish) && (!brand || product.brand === brand));

    const count = document.getElementById("results-count");
    count.textContent = `${filtered.length} ${filtered.length === 1 ? "produto encontrado" : "produtos encontrados"}`;

    const active = document.getElementById("active-filter");
    const activeParts = [];
    if (search) activeParts.push(`busca: “${search}”`);
    if (category) activeParts.push(`categoria: ${category}`);
    if (finish) activeParts.push(`acabamento: ${finish}`);
    if (brand) activeParts.push(`marca: ${brand}`);
    active.hidden = activeParts.length === 0;
    active.textContent = activeParts.length ? `Filtros ativos — ${activeParts.join(" · ")}` : "";

    if (!filtered.length) {
        grid.innerHTML = `<div class="empty-catalog"><div>${icon("search-x")}</div><h3>Nenhum produto encontrado</h3><p>Tente outro termo ou limpe os filtros. Se preferir, use o recomendador para descobrir o produto ideal.</p><button class="btn btn-primary" type="button" id="empty-reset">Limpar filtros</button></div>`;
        document.getElementById("empty-reset").addEventListener("click", resetFilters);
        return;
    }

    grid.innerHTML = filtered.map(product => {
        const iconName = safeIconName(product.icon);
        const imageUrl = safeImageUrl(product.image);
        const visual = imageUrl
            ? `<div class="product-image-frame"><img src="${escapeHtml(imageUrl)}" alt="${escapeHtml(product.name)}" data-icon="${escapeHtml(iconName)}" loading="lazy" referrerpolicy="no-referrer"></div>`
            : `<div class="product-image-placeholder"><span>${icon(iconName)}</span></div>`;
        const tags = [...(product.surface || []).slice(0, 2), ...(product.environments || []).slice(0, 2)]
            .map(tag => `<span>${escapeHtml(tag)}</span>`).join("");
        const stock = Number(product.stock) || 0;
        const price = Number(product.price) || 0;
        return `
        <article class="product-card">
            <div class="product-visual ${imageUrl ? "has-product-image" : ""}">${visual}<small>${escapeHtml(product.category)}</small></div>
            <div class="product-info">
                <span class="product-brand">${escapeHtml(product.brand)}</span>
                <h3>${escapeHtml(product.name)}</h3>
                <p class="product-description">${escapeHtml(product.description)}</p>
                <div class="product-tags">${tags}</div>
                <div class="product-meta"><span>${escapeHtml(product.finish)}</span><span>${stock} em estoque</span></div>
                <div class="product-price">${money(price)}</div>
                <button class="btn btn-primary full-width" type="button" data-product-id="${escapeHtml(product.id)}">Adicionar ao carrinho</button>
            </div>
        </article>`;
    }).join("");
}

function scrollToProducts() {
    document.getElementById("produtos-lista").scrollIntoView({ behavior: "smooth", block: "start" });
}

function setSearch(value) {
    document.getElementById("search-input").value = value;
    document.getElementById("category-filter").value = "";
    document.getElementById("finish-filter").value = "";
    document.getElementById("brand-filter").value = "";
    renderProducts();
    scrollToProducts();
}

function resetFilters() {
    document.getElementById("search-input").value = "";
    document.getElementById("category-filter").value = "";
    document.getElementById("finish-filter").value = "";
    document.getElementById("brand-filter").value = "";
    renderProducts();
}

// Atualização automática: o que mudar no banco (produto novo, preço, estoque) chega aqui sozinho,
// sem recarregar a página. Roda a cada REFRESH_MS enquanto a aba está aberta e ao voltar para ela.
const REFRESH_MS = 15000;

function fillBrandFilter() {
    const brandFilter = document.getElementById("brand-filter");
    const current = brandFilter.value;
    const brands = [...new Set(products.map(p => p.brand).filter(Boolean))].sort();
    [...brandFilter.options].forEach(option => { if (option.value) option.remove(); });
    brands.forEach(brand => {
        const option = document.createElement("option");
        option.value = brand;
        option.textContent = brand;
        brandFilter.appendChild(option);
    });
    brandFilter.value = brands.includes(current) ? current : "";   // mantém o filtro escolhido
}

async function loadProducts({ silent = false } = {}) {
    try {
        const response = await fetch("/api/products", { cache: "no-store" });
        if (!response.ok) throw new Error("Falha ao carregar produtos");
        const fresh = await response.json();
        if (silent && JSON.stringify(fresh) === JSON.stringify(products)) return;   // nada mudou
        products = fresh;
        fillBrandFilter();
        renderProducts();
    } catch (error) {
        // Numa atualização automática que falhou, mantém o que já está na tela.
        if (silent && products.length) return;
        document.getElementById("product-grid").innerHTML = "<p>Não foi possível carregar o catálogo agora.</p>";
    }
}

function startAutoRefresh() {
    setInterval(() => { if (document.visibilityState === "visible") loadProducts({ silent: true }); }, REFRESH_MS);
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible") loadProducts({ silent: true });
    });
}

function addProduct(id) {
    // O id vem do banco e pode ser número ou texto (uuid): compara sempre como texto.
    const product = products.find(p => String(p.id) === String(id));
    if (!product) return;
    addToCart(product);
    const toast = document.getElementById("toast");
    toast.textContent = `${product.name} adicionado ao carrinho.`;
    toast.classList.add("show");
    setTimeout(() => toast.classList.remove("show"), 1800);
}

document.addEventListener("DOMContentLoaded", () => {
    loadProducts();
    startAutoRefresh();
    document.getElementById("product-grid").addEventListener("click", event => {
        const button = event.target.closest("[data-product-id]");
        if (button) addProduct(button.dataset.productId);
    });
    document.getElementById("search-input").addEventListener("input", renderProducts);
    document.getElementById("category-filter").addEventListener("change", renderProducts);
    document.getElementById("finish-filter").addEventListener("change", renderProducts);
    document.getElementById("brand-filter").addEventListener("change", renderProducts);
    document.getElementById("reset-filters").addEventListener("click", resetFilters);
    document.getElementById("clear-search").addEventListener("click", () => setSearch(""));
    document.getElementById("show-all").addEventListener("click", () => { resetFilters(); scrollToProducts(); });
    document.querySelectorAll("[data-category]").forEach(button => button.addEventListener("click", () => {
        document.getElementById("category-filter").value = button.dataset.category;
        document.getElementById("search-input").value = "";
        document.getElementById("finish-filter").value = "";
        document.getElementById("brand-filter").value = "";
        renderProducts();
        scrollToProducts();
    }));
    document.querySelectorAll("[data-search]").forEach(button => button.addEventListener("click", () => setSearch(button.dataset.search)));
});
