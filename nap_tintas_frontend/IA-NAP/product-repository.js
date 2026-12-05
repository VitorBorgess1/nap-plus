// Acesso aos produtos. A fonte é escolhida por PRODUCTS_SOURCE: "json" ou "supabase".
const fs = require("fs");

// Nomes de coluna aceitos para cada campo (português ou inglês)
const FIELD_ALIASES = {
  id: ["id", "product_id", "produto_id"],
  name: ["name", "nome", "title", "titulo"],
  brand: ["brand", "marca"],
  category: ["category", "categoria"],
  finish: ["finish", "acabamento"],
  price: ["price", "preco", "preço", "valor"],
  stock: ["stock", "estoque", "quantity", "quantidade", "qtd"],
  coverage: ["coverage", "rendimento", "cobertura"],
  description: ["description", "descricao", "descrição"],
  image: ["image", "imagem", "image_url", "imagem_url", "foto"],
  icon: ["icon", "icone", "ícone"],
  surface: ["surface", "surfaces", "superficie", "superficies", "superfície", "superfícies"],
  environments: ["environments", "environment", "ambientes", "ambiente"],
  purposes: ["purposes", "purpose", "finalidades", "finalidade"],
  tags: ["tags", "tag"],
};
// Colunas que não entram em "details"
const IGNORED_COLUMNS = ["created_at", "updated_at", "deleted_at", "inserted_at", "criado_em", "atualizado_em", "user_id", "slug", "active", "ativo", "is_active", "ativa"];
const KNOWN_COLUMNS = new Set([...Object.values(FIELD_ALIASES).flat(), ...IGNORED_COLUMNS]);

// Primeiro valor encontrado entre os nomes possíveis da coluna
function pick(row, names) {
  for (const n of names) if (row[n] !== undefined && row[n] !== null) return row[n];
  return undefined;
}

// "R$ 189,90" / "189.90" / 189.9 -> número
function toNumber(value) {
  if (typeof value === "number") return value;
  const s = String(value ?? "").replace(/[^\d.,-]/g, "");
  if (!s) return 0;
  const n = s.includes(",") ? Number(s.replace(/\./g, "").replace(",", ".")) : Number(s);
  return Number.isFinite(n) ? n : 0;
}

// Aceita array, texto JSON ('["a","b"]') ou texto separado por vírgula ("a, b")
function toList(value) {
  if (Array.isArray(value)) return value.map((v) => String(v).trim()).filter(Boolean);
  if (typeof value !== "string" || !value.trim()) return [];
  const t = value.trim();
  if (t.startsWith("[")) {
    try { return toList(JSON.parse(t)); } catch { /* segue para a separação por vírgula */ }
  }
  return t.replace(/^[{[]|[}\]]$/g, "").split(/[,;|]/).map((v) => v.replace(/^"|"$/g, "").trim()).filter(Boolean);
}

// Colunas extras (tempo_secagem, diluicao, cores...) vão para "details"
function extractDetails(row) {
  const details = {};
  for (const [key, value] of Object.entries(row)) {
    if (KNOWN_COLUMNS.has(key) || value === null || value === undefined || value === "") continue;
    if (Array.isArray(value) && !value.length) continue;
    // [CORREÇÃO] Cores sempre viram lista limpa (a coluna pode vir como texto '["Azul","Gelo"]'): sem aspas/colchetes e sem corte de 500 caracteres.
    if (["cor", "cores", "color", "colors"].includes(key)) {
      const list = toList(value);
      if (list.length) details[key] = list;
      continue;
    }
    details[key] = typeof value === "string" ? value.slice(0, 500) : value;
  }
  return details;
}

// Deixa o produto no formato padrão usado pela IA
function normalizeProduct(p) {
  const get = (field) => pick(p, FIELD_ALIASES[field]);
  return {
    ...p,
    id: get("id"),
    name: String(get("name") ?? ""),
    brand: String(get("brand") ?? ""),
    category: String(get("category") ?? ""),
    finish: String(get("finish") ?? ""),
    coverage: String(get("coverage") ?? ""),
    description: String(get("description") ?? ""),
    image: get("image") ?? "",
    icon: get("icon") ?? "",
    price: toNumber(get("price")),
    stock: toNumber(get("stock")),
    surface: toList(get("surface")),
    environments: toList(get("environments")),
    purposes: toList(get("purposes")),
    tags: toList(get("tags")),
    details: extractDetails(p),
  };
}

// Produto sem coluna de ativo é considerado ativo
function isActive(row) {
  const flag = pick(row, ["active", "ativo", "is_active", "ativa"]);
  return flag === undefined || flag === null || !(flag === false || flag === "false" || flag === 0);
}

// Produtos lidos de um arquivo JSON (usado em desenvolvimento)
class JsonProductRepository {
  constructor(filePath, fallbackFilePath) {
    this.filePath = filePath; // data/products.json do site
    this.fallbackFilePath = fallbackFilePath; // products-test.json, se o outro não existir
  }

  // Lê o arquivo toda vez para pegar alterações de estoque
  async listAll() {
    const file = fs.existsSync(this.filePath) ? this.filePath : this.fallbackFilePath;
    const raw = await fs.promises.readFile(file, "utf-8");
    return JSON.parse(raw).map(normalizeProduct);
  }

  async getById(id) {
    const all = await this.listAll();
    return all.find((p) => String(p.id) === String(id)) || null;
  }
}

// Produtos lidos do Supabase pela API REST (usa o fetch do Node 18+)
class SupabaseProductRepository {
  constructor({ url, key, table, stockTable = "", cacheSeconds = 3, untrackedStock = 100, fetchImpl = globalThis.fetch }) {
    if (!url || !key) {
      throw new Error("PRODUCTS_SOURCE=supabase exige SUPABASE_URL e SUPABASE_KEY no arquivo .env da IA-NAP.");
    }
    this.url = url;
    this.key = key;
    this.table = table;
    this.stockTable = stockTable; // opcional
    this.cacheMs = Math.max(0, cacheSeconds) * 1000;
    // Estoque usado para produto sem nenhum registro de estoque (0 = esconder)
    this.untrackedStock = Math.max(0, Number(untrackedStock) || 0);
    this.fetch = fetchImpl;
    this.cache = null; // { at, products }
  }

  // Lê todas as linhas de uma tabela
  async fetchTable(table) {
    const endpoint = `${this.url}/rest/v1/${encodeURIComponent(table)}?select=*&limit=1000`;
    let res;
    try {
      res = await this.fetch(endpoint, {
        headers: { apikey: this.key, Authorization: `Bearer ${this.key}`, Accept: "application/json" },
        signal: AbortSignal.timeout(8000),
      });
    } catch (err) {
      throw new Error(`Não foi possível conectar ao Supabase (${err.message}). Confira SUPABASE_URL.`);
    }
    if (!res.ok) {
      const body = await res.text().catch(() => "");
      const hint =
        body.includes("PGRST125") ? "A SUPABASE_URL está com caminho extra. Use só https://SEU-PROJETO.supabase.co (sem /rest/v1 e sem nada depois)."
        : res.status === 404 ? `Tabela "${table}" não encontrada ou não exposta na Data API (confira o nome e "Exposed tables").`
        : res.status === 401 || res.status === 403 ? `Acesso recusado à tabela "${table}" (confira SUPABASE_KEY, a policy de SELECT e "Exposed tables").`
        : "";
      throw new Error(`Supabase respondeu ${res.status}. ${hint} ${body.slice(0, 200)}`.trim());
    }
    const rows = await res.json();
    if (!Array.isArray(rows)) throw new Error(`Resposta inesperada do Supabase para "${table}" (não é uma lista).`);
    // Lista vazia pode ser falta de policy de SELECT no RLS
    if (!rows.length) console.warn(`[IA-NAP] A tabela "${table}" voltou vazia. Se ela tem dados, falta uma policy de SELECT (RLS).`);
    return rows;
  }

  // Produtos com o estoque já calculado. Usa um cache curto para não consultar o banco a cada mensagem.
  async listAll() {
    if (this.cache && Date.now() - this.cache.at < this.cacheMs) return this.cache.products;

    const [rows, stockRows] = await Promise.all([
      this.fetchTable(this.table),
      this.stockTable
        ? this.fetchTable(this.stockTable).catch((err) => {
            if (!String(err.message).startsWith("Supabase respondeu 404")) throw err;
            // Sem tabela de estoque: usa a coluna da própria tabela de produtos
            console.warn(`[IA-NAP] Tabela de estoque "${this.stockTable}" não existe; usando a coluna de estoque de "${this.table}".`);
            this.stockTable = "";
            return null;
          })
        : Promise.resolve(null),
    ]);

    // Soma o estoque por produto (pode haver mais de uma linha)
    let stockByProduct = null;
    if (stockRows) {
      stockByProduct = new Map();
      for (const r of stockRows) {
        const pid = String(pick(r, ["produto_id", "product_id"]) ?? "");
        const qty = toNumber(pick(r, ["quantidade", "quantity", "qtd", "estoque", "stock"]));
        if (pid) stockByProduct.set(pid, (stockByProduct.get(pid) || 0) + qty);
      }
    }

    const products = rows
      .filter(isActive)
      .map((r) => {
        // Ordem: tabela de estoque, coluna do produto, valor padrão
        const pid = String(r.id);
        if (stockByProduct?.has(pid)) return normalizeProduct({ ...r, stock: stockByProduct.get(pid) });
        const own = pick(r, ["stock", "estoque", "quantity", "quantidade", "qtd"]);
        if (own !== undefined && own !== null) return normalizeProduct(r);
        // Usando tabela de estoque, produto sem linha nela fica com 0
        if (stockByProduct) return normalizeProduct({ ...r, stock: 0 });
        return normalizeProduct({ ...r, stock: this.untrackedStock });
      });
    this.cache = { at: Date.now(), products };
    return products;
  }

  async getById(id) {
    const all = await this.listAll();
    return all.find((p) => String(p.id) === String(id)) || null;
  }
}
function createProductRepository(config) {
  if (config.productsSource === "json") {
    return new JsonProductRepository(config.productsFile, config.productsTestFile);
  }
  if (config.productsSource === "supabase") {
    return new SupabaseProductRepository({
      url: config.supabaseUrl,
      key: config.supabaseKey,
      table: config.supabaseTable,
      stockTable: config.supabaseStockTable,
      cacheSeconds: config.supabaseCacheSeconds,
      untrackedStock: config.supabaseUntrackedStock,
    });
  }
  throw new Error(`PRODUCTS_SOURCE="${config.productsSource}" inválido. Use "json" ou "supabase".`);
}

module.exports = { JsonProductRepository, SupabaseProductRepository, createProductRepository, normalizeProduct };