// Fluxo da assistente:
//   cliente -> Gemini interpreta -> busca no catálogo/estoque -> Gemini escreve a resposta -> cliente
// O llm e o repository são recebidos por parâmetro para facilitar os testes.

const { buildVocabulary, searchProducts, normalizeText } = require("./product-search");
const { buildInterpretSystem, RESPOND_SYSTEM, INTERPRET_SCHEMA, RESPOND_SCHEMA } = require("./prompts");
const { cleanDescription } = require("./product-text");

// Mensagens fixas, que não passam pelo Gemini
const REDIRECT_MESSAGE =
  "Desculpe, estou aqui para ajudar você a encontrar a melhor solução para o seu projeto com a NAP Tintas. Quer me contar o que você pretende pintar ou qual problema está enfrentando?";
const GREETING_MESSAGE =
  "Olá! Sou a assistente da NAP Tintas. Me conte o que você quer pintar ou qual problema está enfrentando (umidade, mofo, parede descascando...) e eu procuro os melhores produtos para você.";
const DEFAULT_QUESTION =
  "Pode me contar um pouco mais? O que você pretende pintar (parede, madeira, metal, piso...) e em qual ambiente?";
const NO_MATCH_MESSAGE =
  "Não encontrei informações suficientes no catálogo para confirmar produtos para essa necessidade. Para evitar uma recomendação inadequada, recomendo confirmar com a equipe da NAP Tintas. Se quiser, me conte mais detalhes (o que será pintado, ambiente, problema) e eu tento novamente.";
const COLOR_LIMITATION =
  "O catálogo atual não traz informações de cores dos produtos, então não consigo confirmar a cor desejada.";
const NO_PRICE_TEXT = "preço sob consulta com a equipe da NAP Tintas";

// 189.9 -> "R$ 189,90"
const brl = (n) => `R$ ${Number(n).toFixed(2).replace(".", ",")}`;
// Preço 0 ou vazio = ainda não cadastrado
const hasPrice = (p) => Number(p.price) > 0;

// Mantém só as últimas mensagens válidas do histórico
function sanitizeHistory(history, config) {
  if (!Array.isArray(history)) return [];
  return history
    .filter((m) => m && (m.role === "user" || m.role === "assistant") && typeof m.text === "string" && m.text.trim())
    .slice(-config.maxHistoryMessages)
    .map((m) => ({ role: m.role, text: m.text.trim().slice(0, 800) }));
}

// Converte o histórico para o formato do Gemini ("user" / "model")
function toGeminiContents(history, message) {
  const contents = history.map((m) => ({ role: m.role === "assistant" ? "model" : "user", parts: [{ text: m.text }] }));
  contents.push({ role: "user", parts: [{ text: message }] });
  return contents;
}

// Valida o JSON que o Gemini devolveu na etapa 1
function normalizeNeed(raw, vocabulary) {
  const r = raw && typeof raw === "object" ? raw : {};
  const str = (v) => (typeof v === "string" && v.trim() ? v.trim() : null);
  const arr = (v) => (Array.isArray(v) ? v.filter((x) => typeof x === "string" && x.trim()) : []);
  // Só mantém valores que existem no catálogo
  const onlyKnown = (list, known) =>
    arr(list).map((x) => known.find((k) => normalizeText(k) === normalizeText(x))).filter(Boolean);
  const hints = r.catalog_hints || {};
  const budgetNum = Number(r.budget);
  const need = {
    intent: ["product_recommendation", "greeting", "out_of_scope"].includes(r.intent) ? r.intent : "product_recommendation",
    problem: str(r.problem),
    product_name: str(r.product_name),
    environment: str(r.environment),
    environment_type: ["interno", "externo"].includes(r.environment_type) ? r.environment_type : null,
    surface: str(r.surface),
    color: str(r.color),
    color_related: arr(r.color_related).slice(0, 6), // cores parecidas, usadas só na busca
    finish: str(r.finish),
    brand: str(r.brand),
    budget: Number.isFinite(budgetNum) && budgetNum > 0 ? budgetNum : null,
    quantity: str(r.quantity),
    desired_features: arr(r.desired_features).slice(0, 6),
    catalog_hints: {
      categories: onlyKnown(hints.categories, vocabulary.categories),
      environments: onlyKnown(hints.environments, vocabulary.environments),
      purposes: onlyKnown(hints.purposes, vocabulary.purposes),
      tags: onlyKnown(hints.tags, vocabulary.tags),
      surfaces: onlyKnown(hints.surfaces, vocabulary.surfaces),
    },
    search_terms: arr(r.search_terms).slice(0, 6),
    needs_products: r.needs_products !== false,
    needs_more_information: r.needs_more_information === true,
    question: str(r.question),
  };
  // Se o cliente já deu informação suficiente, não pede mais detalhes
  // (alguns modelos pedem mais informação sem necessidade)
  const h = need.catalog_hints;
  // Só a categoria não basta ("preciso de uma tinta boa"): precisa vir com ambiente ou superfície
  const hasSpecifics = Boolean(
    need.problem || need.product_name || h.purposes.length || h.tags.length ||
    (h.categories.length && (need.environment || need.surface || h.surfaces.length || h.environments.length))
  );
  if (need.needs_more_information && hasSpecifics) need.needs_more_information = false;
  return need;
}

// Dados do produto enviados ao Gemini na etapa 2
const COLOR_KEYS = ["cor", "cores", "color", "colors"];
function toFacts(entry, showColors = true) {
  const p = entry.product;
  // Se o cliente não falou de cor, as cores ficam de fora (senão o Gemini cita cores soltas)
  const details = showColors ? p.details : Object.fromEntries(Object.entries(p.details || {}).filter(([k]) => !COLOR_KEYS.includes(normalizeText(k))));
  return {
    id: p.id, name: p.name, brand: p.brand, category: p.category, finish: p.finish,
    price: hasPrice(p) ? p.price : null, price_text: hasPrice(p) ? brl(p.price) : NO_PRICE_TEXT,
    coverage: p.coverage, description: cleanDescription(p.description),
    stock_units: p.stock, surface: p.surface, tags: p.tags,
    details, // colunas extras do Supabase (secagem, diluição, cores...)
    environments: p.environments, purposes: p.purposes,
    compatibility: entry.compatibility, match_reasons: entry.reasons, notes: entry.notes,
    within_budget: entry.within_budget,
    matching_colors: entry.matching_colors,
    similar_colors: entry.similar_colors,
    problem_in_description: entry.problem_in_description,
  };
}

// Dados dos cards mostrados no site (vêm do catálogo, não do Gemini)
function toCard(entry, available) {
  const p = entry.product;
  return {
    id: p.id, name: p.name, brand: p.brand, category: p.category, finish: p.finish,
    price: hasPrice(p) ? p.price : null, stock: p.stock, coverage: p.coverage, description: cleanDescription(p.description),
    image: p.image, icon: p.icon, compatibility: entry.compatibility, available,
  };
}

// Mensagem padrão caso a etapa 2 falhe ou seja reprovada na validação
function buildFallbackMessage(result) {
  const parts = [];
  if (result.unavailable.length) {
    parts.push(`Encontrei uma opção que combina com o que você descreveu (${result.unavailable.map((u) => u.product.name).join(", ")}), mas ela está sem estoque no momento.`);
  }
  if (result.available.length) {
    parts.push(`Estas opções disponíveis podem atender ao seu caso: ${result.available.map((a) => `${a.product.name} (${hasPrice(a.product) ? brl(a.product.price) : NO_PRICE_TEXT})`).join("; ")}.`);
  }
  parts.push(...result.limitations);
  return parts.join(" ");
}

// Aceita "139,90" e também "139.90", que o Gemini às vezes usa
function parseMoney(raw) {
  const s = raw.trim();
  if (s.includes(",")) return Number(s.replace(/\./g, "").replace(",", ".")); // "1.189,90"
  const parts = s.split(".");
  if (parts.length > 1 && parts[parts.length - 1].length === 2) return Number(s); // "139.90"
  return Number(s.replace(/\./g, "")); // "1.189"
}

// Todo valor "R$ ..." do texto precisa ser um preço real do catálogo
function pricesAreValid(message, allowedNumbers) {
  const found = [...String(message).matchAll(/R\$\s*([\d.,]+)/g)];
  return found.every((m) => {
    const value = parseMoney(m[1].replace(/[.,]+$/, "")); // tira pontuação no final ("139,90,")
    return allowedNumbers.some((a) => Math.abs(a - value) < 0.005);
  });
}

// A mensagem do cliente vai entre aspas triplas no prompt. Removemos aspas triplas e o marcador
// "DADOS REAIS DO SISTEMA" para o cliente não conseguir simular um bloco de dados falso.
function quoteForPrompt(text) {
  return String(text)
    .replace(/"{3,}/g, '"')
    .replace(/DADOS\s+REAIS\s+DO\s+SISTEMA/gi, "dados do sistema");
}

// A assistente não pode mandar links
function containsLink(message) {
  return /https?:\/\/|www\./i.test(String(message));
}

function createNapAI({ llm, repository, config }) {
  return {
    async chat({ message, history }) {
      // Tempo máximo da conversa inteira (as duas etapas, com novas tentativas e modelo reserva)
      const budgetMs = Number(config.chatBudgetMs) > 0 ? Number(config.chatBudgetMs) : 0;
      const deadline = budgetMs ? Date.now() + budgetMs : undefined;
      const minStage2Ms = Number(config.minStage2Ms) > 0 ? Number(config.minStage2Ms) : 0;
      const text = String(message || "").trim().slice(0, config.maxMessageLength);
      if (!text) {
        const err = new Error("Mensagem vazia.");
        err.status = 400;
        throw err;
      }
      const cleanHistory = sanitizeHistory(history, config);

      // Etapa 1: o Gemini interpreta o que o cliente quer
      const products = await repository.listAll();
      const vocabulary = buildVocabulary(products);
      let need;
      try {
        const rawNeed = await llm.generateJson({
          system: buildInterpretSystem(vocabulary),
          contents: toGeminiContents(cleanHistory, text),
          temperature: 0.1,
          schema: INTERPRET_SCHEMA,
          deadline,
        });
        need = normalizeNeed(rawNeed, vocabulary);
      } catch (err) {
        console.warn("[IA-NAP] Etapa 1 (interpretação) falhou:", err.message);
        return {
          need: null, products: [], unavailable: [], intent: "product_recommendation", needs_more_information: true,
          message: "Desculpe, tive uma instabilidade para entender sua mensagem agora. Pode tentar novamente?",
        };
      }

      // Só considera orçamento se o próprio cliente citou algum valor
      // (às vezes o modelo pega um preço das respostas anteriores da IA)
      const userSaid = [...cleanHistory.filter((m) => m.role === "user").map((m) => m.text), text].join(" ");
      if (need.budget !== null && !/\d|\bmil\b/i.test(userSaid)) need.budget = null;

      const base = { need, products: [], unavailable: [], intent: need.intent, needs_more_information: false };

      if (need.intent === "out_of_scope") return { ...base, message: REDIRECT_MESSAGE };
      if (need.intent === "greeting") return { ...base, message: GREETING_MESSAGE };
      if (need.needs_more_information) {
        return { ...base, needs_more_information: true, message: need.question || DEFAULT_QUESTION };
      }

      // Busca no catálogo
      const found = searchProducts(products, need, { max: config.maxRecommendations });

      // Avisos que vão junto com a resposta
      const limitations = [];
      const hasColor = (p) => p.color || p.colors || Object.keys(p.details || {}).some((k) => ["cor", "cores", "color", "colors"].includes(normalizeText(k)));
      const catalogHasColors = products.some(hasColor);
      if (need.color && !catalogHasColors) limitations.push(COLOR_LIMITATION);
      if (found.budget !== null && found.available.length && found.available.every((a) => a.within_budget === false)) {
        limitations.push(`Nenhuma das opções disponíveis compatíveis custa até ${brl(found.budget)} por unidade.`);
      }
      // Nenhuma opção tem a cor exata: sugere tons próximos ou consultar a equipe
      if (need.color && catalogHasColors && found.available.length && !found.available.some((a) => a.matching_colors.length)) {
        const similar = [...new Set(found.available.flatMap((a) => a.similar_colors))].slice(0, 8);
        limitations.push(similar.length
          ? `Não encontrei a cor "${need.color}" exatamente entre as opções adequadas ao seu caso, mas há tons próximos cadastrados: ${similar.join(", ")}. Para a cor exata, consulte a disponibilidade com a equipe da NAP Tintas.`
          : `Não encontrei a cor "${need.color}" nem tons próximos entre as opções adequadas ao seu caso. Consulte a disponibilidade dessa cor com a equipe da NAP Tintas.`);
      }
      // Produto sem preço cadastrado
      if (found.available.some((a) => !hasPrice(a.product))) {
        limitations.push(found.budget !== null
          ? `O valor de alguns produtos deve ser consultado com a equipe da NAP Tintas (ainda sem preço cadastrado), então não consigo confirmar se cabem no orçamento de ${brl(found.budget)}.`
          : "O valor de alguns produtos deve ser consultado com a equipe da NAP Tintas (ainda sem preço cadastrado).");
      }
      if (found.relaxed) limitations.push("As alternativas disponíveis têm compatibilidade menor com o pedido original.");
      const result = { ...found, limitations };

      // Nada encontrado
      if (!found.available.length && !found.unavailable.length) {
        return { ...base, message: [NO_MATCH_MESSAGE, ...limitations].join(" ") };
      }

      // Etapa 2: o Gemini escreve a resposta usando só os dados do catálogo
      // As cores só entram se o cliente falou de cor ou citou um produto
      const showColors = Boolean(need.color || need.product_name || /\b(cor|cores|tom|tons|tonalidade|tonalidades)\b/i.test(text));
      const facts = {
        customer_need: need,
        available_products: found.available.map((e) => toFacts(e, showColors)),
        unavailable_products: found.unavailable.map((u) => ({ id: u.product.id, name: u.product.name, brand: u.product.brand, reason: "sem estoque no momento" })),
        limitations,
      };
      let messageText;
      let chosen = found.available;
      // Se sobrou pouco tempo depois da etapa 1, pula a etapa 2 e responde com a mensagem padrão
      const noTimeForStage2 = Boolean(deadline) && deadline - Date.now() < minStage2Ms;
      if (noTimeForStage2) {
        console.warn("[IA-NAP] Pouco tempo sobrando: etapa 2 pulada, usando mensagem padrão.");
        messageText = buildFallbackMessage(result);
      } else try {
        const out = await llm.generateJson({
          system: RESPOND_SYSTEM,
          contents: [{ role: "user", parts: [{ text: `Mensagem do cliente: """${quoteForPrompt(text)}"""\n\nDADOS REAIS DO SISTEMA:\n${JSON.stringify(facts)}` }] }],
          temperature: 0.4,
          schema: RESPOND_SCHEMA,
          deadline,
        });
        messageText = typeof out?.message === "string" ? out.message.trim() : "";
        // Só aceita ids de produtos disponíveis
        const ids = Array.isArray(out?.recommended_ids) ? out.recommended_ids.map(String) : [];
        const picked = ids.map((id) => found.available.find((a) => String(a.product.id) === id)).filter(Boolean);
        if (picked.length) chosen = picked;
        const allowed = [...found.available, ...found.unavailable].map((a) => a.product.price).filter((v) => v > 0);
        if (found.budget !== null) allowed.push(found.budget);
        if (!messageText || !pricesAreValid(messageText, allowed) || containsLink(messageText)) {
          console.warn("[IA-NAP] Resposta do Gemini descartada (vazia, com preço que não bate com o cadastro ou com link):", JSON.stringify(messageText));
          messageText = buildFallbackMessage(result);
        }
      } catch (err) {
        console.warn("[IA-NAP] Etapa 2 falhou, usando mensagem padrão:", err.message);
        messageText = buildFallbackMessage(result);
      }

      return {
        ...base,
        message: messageText,
        products: chosen.map((e) => toCard(e, true)),
        unavailable: found.unavailable.map((u) => ({ id: u.product.id, name: u.product.name })),
      };
    },
  };
}

module.exports = { createNapAI, REDIRECT_MESSAGE, NO_MATCH_MESSAGE, normalizeNeed, pricesAreValid };