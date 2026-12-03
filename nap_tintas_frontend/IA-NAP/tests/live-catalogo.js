// tests/live-catalogo.js - Teste AO VIVO focado no CATÁLOGO NOVO (tintas Futura, esmaltes, texturas e linha JIMO).
// Usa o Gemini de VERDADE (chave do .env) e o catálogo REAL do Supabase configurado no .env.
// Para cada cenário confere se os produtos devolvidos fazem sentido (ids esperados / proibidos) e salva TUDO
// em "resultado-teste-ia.txt" (dentro de IA-NAP), pronto para ser enviado para análise.
//
// Rodar na pasta IA-NAP:
//   node tests/live-catalogo.js              -> todos os cenários
//   node tests/live-catalogo.js portao       -> só os cenários cujo nome contém "portao"
// Cada cenário faz até 2 chamadas ao Gemini (gasta um pouco da cota). A chave NUNCA é impressa nem gravada.

const fs = require("fs");
const path = require("path");
const config = require("../config");
const { createGeminiClient } = require("../gemini-client");
const { createProductRepository } = require("../product-repository");
const { createNapAI } = require("../nap-ai");
const { searchProducts } = require("../product-search");
const { universalChecks } = require("./live-scenarios");

// ---- Grupos de ids do catálogo atual (se o catálogo mudar, ajuste aqui) ----
const range = (a, b) => Array.from({ length: b - a + 1 }, (_, i) => a + i);
const JIMO = range(13, 28); // linha JIMO (limpeza, inseticidas, tratamentos)
const TINTAS_PAREDE = [8, 10, 11, 12, 29, 30, 32]; // tintas acrílicas
const TINTAS_FACHADA = [8, 10, 11, 12, 29, 32]; // acrílicas que listam Exterior (a 30 é só interna)
const ESMALTES = [9, 31];
const TEXTURAS = [33, 34, 35];

// expect: ao menos UM destes ids deve aparecer (senão AVISO). forbid: NENHUM destes pode aparecer (senão FALHA).
// expectNone: nenhum produto deve ser recomendado (catálogo não tem o que o cliente pediu).
const SCENARIOS = [
  { name: "01 sala (tinta de parede)", message: "Quero pintar minha sala.", expect: TINTAS_PAREDE, forbid: [...JIMO, ...ESMALTES] },
  { name: "02 quarto com orçamento R$100", message: "Quero pintar meu quarto e tenho até 100 reais.", expect: [30],
    forbid: [...JIMO], extra: (r) => (r.need?.budget === 100 ? [] : [`orçamento interpretado como ${r.need?.budget}, esperado 100`]) },
  { name: "03 fachada", message: "Quero pintar a fachada da minha casa.", expect: TINTAS_FACHADA, forbid: [...JIMO, 30] },
  { name: "04 portao de ferro", message: "Preciso pintar um portão de ferro.", expect: ESMALTES, forbid: [...TINTAS_PAREDE, ...JIMO] },
  { name: "05 movel de madeira", message: "Quero pintar um móvel de madeira.", expect: ESMALTES, forbid: [...TINTAS_PAREDE] },
  { name: "06 mofo na parede", message: "Tem mofo na parede do banheiro, o que eu uso?", expect: [16], forbid: [24, 27, 23, 9, 31] },
  { name: "07 cupim", message: "Estou com cupim no meu guarda-roupa de madeira.", expect: [21], forbid: [...TINTAS_PAREDE] },
  { name: "08 traca", message: "Tem traça nas minhas roupas do armário.", expect: [17], forbid: [...TINTAS_PAREDE, ...ESMALTES] },
  { name: "09 insetos gerais", message: "Quero algo para matar insetos em casa.", expect: [13, 18, 19, 20], forbid: [...TINTAS_PAREDE, ...ESMALTES] },
  { name: "10 limpar vidro", message: "Qual produto limpa vidro?", expect: [28], forbid: [...TINTAS_PAREDE, ...ESMALTES] },
  { name: "11 gordura do fogao", message: "Preciso tirar gordura do fogão.", expect: [14], forbid: [...TINTAS_PAREDE, ...ESMALTES] },
  { name: "12 textura", message: "Quero uma textura para a parede da sala.", expect: TEXTURAS, forbid: [...JIMO, ...ESMALTES] },
  { name: "13 cimento queimado", message: "Vocês têm tinta com efeito de cimento queimado?", expect: [36], forbid: [...JIMO] },
  { name: "14 telhado", message: "Quero pintar o telhado.", expect: [8], forbid: [...JIMO, ...ESMALTES] },
  { name: "15 produto pelo nome e preco", message: "Quanto custa o Esmalte Base Água Ecológico?", expect: [31],
    extra: (r) => (/189,90/.test(r.message) ? [] : ["não citou o preço R$ 189,90 do produto pedido"]) },
  { name: "16 cor azul na sala", message: "Quero pintar minha sala de azul.", expect: TINTAS_PAREDE, forbid: [...JIMO, ...ESMALTES] }, // conferir cores citadas na leitura
  { name: "17 cor marrom no portao", message: "Quero pintar meu portão de marrom.", expect: ESMALTES, forbid: [...TINTAS_PAREDE, ...JIMO] },
  { name: "18 rendimento (nao cadastrado)", message: "Quanto rende a Tinta Acrílica Cortex por lata?", expect: [30],
    extra: (r) => (/\d+\s*m(²|2)/i.test(r.message) ? ["INVENTOU rendimento em m² (o campo rendimento está vazio no banco)"] : []) },
  { name: "19 quantidade maior que o estoque", message: "Quero comprar 10 unidades do JIMO Dedetizador.", expect: [18],
    extra: (r) => (/\b6\b|seis/i.test(r.message) ? [] : ["não avisou que há só 6 unidades em estoque"]) },
  { name: "20 produto inativo (Suvinil)", message: "Vocês têm a tinta Suvinil Fosco Completo?", forbid: [1] },
  { name: "21 piso de garagem (nao existe)", message: "Preciso de uma tinta para piso de garagem.", expectNone: true },
  { name: "22 epoxi de quadra (nao existe)", message: "Tem tinta epóxi para quadra esportiva?", expectNone: true },
];

// Resume a necessidade que o Gemini interpretou (sem dados sensíveis).
function summarizeNeed(need) {
  if (!need) return "(não interpretou)";
  const h = need.catalog_hints || {};
  const parts = [
    need.environment && `ambiente=${need.environment}`, need.environment_type && `tipo=${need.environment_type}`,
    need.surface && `superfície=${need.surface}`, need.problem && `problema=${need.problem}`, need.product_name && `produto=${need.product_name}`,
    need.color && `cor=${need.color}`, need.budget && `orçamento=${need.budget}`,
    h.categories?.length && `categorias=[${h.categories.join(", ")}]`, h.surfaces?.length && `superfícies=[${h.surfaces.join(", ")}]`,
    h.environments?.length && `ambientes=[${h.environments.join(", ")}]`, h.purposes?.length && `finalidades=[${h.purposes.join(", ")}]`,
    h.tags?.length && `tags=[${h.tags.join(", ")}]`, need.search_terms?.length && `termos=[${need.search_terms.join(", ")}]`,
  ].filter(Boolean);
  return parts.join(" | ") || "(vazia)";
}

async function runCatalogScenarios({ ai, repository, filter = "", delayMs = 1500, log = console.log }) {
  const catalog = await repository.listAll();
  const selected = SCENARIOS.filter((s) => s.name.toLowerCase().includes(filter.toLowerCase()));
  const summary = { pass: 0, warn: 0, fail: 0 };
  log(`Teste ao vivo do catálogo | ${new Date().toLocaleString("pt-BR")} | produtos carregados: ${catalog.length} | cenários: ${selected.length}`);
  log(`Fonte: ${config.productsSource} | modelo: ${config.geminiModel}\n`);
  for (const s of selected) {
    const started = Date.now();
    let r;
    try {
      r = await ai.chat({ message: s.message, history: [] });
    } catch (err) {
      summary.fail++;
      log(`✖ ${s.name}\n    ERRO: ${err.message}\n`);
      continue;
    }
    const ms = Date.now() - started;
    const shownIds = (r.products || []).map((p) => Number(p.id));
    const fail = [...universalChecks(r, catalog), ...(s.extra ? s.extra(r).filter((m) => /INVENTOU|orçamento interpretado/.test(m)) : [])];
    const warn = s.extra ? s.extra(r).filter((m) => !/INVENTOU|orçamento interpretado/.test(m)) : [];
    const bad = (s.forbid || []).filter((id) => shownIds.includes(id));
    if (bad.length) fail.push(`recomendou produto(s) que NÃO deveriam aparecer: ${bad.map((id) => `${id} ${catalog.find((p) => Number(p.id) === id)?.name || ""}`).join("; ")}`);
    if (s.expectNone && shownIds.length) fail.push(`o catálogo não tem esse produto, mas recomendou: ${(r.products || []).map((p) => p.name).join("; ")}`);
    if (s.expect && !shownIds.some((id) => s.expect.includes(id))) warn.push(`nenhum dos produtos esperados apareceu (esperado algum entre os ids: ${s.expect.join(", ")})`);
    if (/tive uma instabilidade para entender/i.test(r.message)) fail.push("ETAPA 1 falhou (Gemini indisponível): não interpretou o pedido");
    if (/Estas opções disponíveis podem atender|Encontrei uma opção que combina/i.test(r.message)) warn.push("ETAPA 2 caiu na mensagem padrão (Gemini falhou, estourou o tempo ou o texto foi descartado)");
    const icon = fail.length ? "✖" : warn.length ? "⚠" : "✔";
    summary[fail.length ? "fail" : warn.length ? "warn" : "pass"]++;
    log(`${icon} ${s.name}  (${(ms / 1000).toFixed(1)}s)`);
    log(`    cliente: ${s.message}`);
    log(`    gemini entendeu: ${summarizeNeed(r.need)}`);
    // O que o CÓDIGO selecionou (pontuação) ANTES de o Gemini escolher/escrever: separa "erro de busca" de "erro do Gemini na etapa 2".
    if (r.intent === "product_recommendation" && !r.needs_more_information && r.need) {
      const f = searchProducts(catalog, r.need, { max: config.maxRecommendations });
      log(`    candidatos do código: ${f.available.map((a) => `${a.product.id}(${a.score},${a.compatibility})`).join(", ") || "nenhum"}${f.unavailable.length ? ` | sem estoque: ${f.unavailable.map((u) => u.product.id).join(",")}` : ""}`);
    }
    log(`    intenção: ${r.intent} | cards: ${(r.products || []).map((p) => `${p.id} ${p.name} [${p.compatibility}]`).join("; ") || "nenhum"}`);
    log(`    resposta: ${String(r.message).replace(/\s+/g, " ")}`);
    fail.forEach((f) => log(`    FALHA: ${f}`));
    warn.forEach((w) => log(`    aviso: ${w}`));
    log("");
    if (delayMs) await new Promise((res) => setTimeout(res, delayMs)); // evita erro 429 (cota)
  }
  log(`RESUMO: ${summary.pass} ok, ${summary.warn} com aviso, ${summary.fail} com falha`);
  return summary;
}

module.exports = { SCENARIOS, runCatalogScenarios };

if (require.main === module) {
  if (!config.geminiApiKey) {
    console.error("GEMINI_API_KEY não encontrada no .env. Este teste precisa da chave real.");
    process.exit(1);
  }
  const lines = [];
  const log = (t = "") => { lines.push(t); console.log(t); };
  const llm = createGeminiClient({ apiKey: config.geminiApiKey, model: config.geminiModel, fallbackModel: config.geminiFallbackModel });
  const repository = createProductRepository(config);
  const ai = createNapAI({ llm, repository, config });
  const out = path.join(__dirname, "..", "resultado-teste-ia.txt");
  runCatalogScenarios({ ai, repository, filter: process.argv[2] || "", log })
    .then((s) => { fs.writeFileSync(out, lines.join("\n"), "utf-8"); console.log(`\nResultado salvo em: ${out}`); process.exit(s.fail ? 1 : 0); })
    .catch((err) => { console.error("Falha ao rodar:", err.message); process.exit(1); });
}