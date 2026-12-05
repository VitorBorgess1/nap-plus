// Configurações da IA, lidas do .env

require("dotenv").config();
const path = require("path");

const config = {
  geminiApiKey: process.env.GEMINI_API_KEY || "",
  geminiModel: process.env.GEMINI_MODEL || "gemini-3.8-flash",
  // Usado se o modelo principal falhar
  geminiFallbackModel: process.env.GEMINI_FALLBACK_MODEL || "gemini-3.5-flash-lite",
  port: Number(process.env.PORT) || 3001,
  // Sites que podem chamar a IA (CORS)
  allowedOrigins: (process.env.ALLOWED_ORIGINS || "http://127.0.0.1:5000,http://localhost:5000")
    .split(",")
    .map((o) => o.trim())
    .filter(Boolean),
  // "supabase" (padrão) ou "json". O Flask lê a mesma variável, então os dois usam o mesmo catálogo.
  productsSource: process.env.PRODUCTS_SOURCE || "supabase",
  // Aceita a URL com ou sem "/rest/v1" no final
  supabaseUrl: (process.env.SUPABASE_URL || "").trim().replace(/\/+$/, "").replace(/\/rest\/v1$/, ""),
  supabaseKey: process.env.SUPABASE_KEY || "",
  supabaseTable: process.env.SUPABASE_TABLE || "products",
  // Vazio = estoque fica numa coluna da própria tabela de produtos
  supabaseStockTable: process.env.SUPABASE_STOCK_TABLE ?? "estoque",
  supabaseCacheSeconds: Number(process.env.SUPABASE_CACHE_SECONDS ?? 3),
  // Estoque de produto sem registro de estoque (0 = não mostra)
  supabaseUntrackedStock: Number(process.env.SUPABASE_UNTRACKED_STOCK ?? 100),
  productsFile:
    process.env.PRODUCTS_FILE || path.join(__dirname, "..", "data", "products.json"),
  // Usado se data/products.json não existir
  productsTestFile: path.join(__dirname, "products-test.json"),
  // Tempo máximo de uma conversa (as duas etapas). O Flask espera até 90s.
  chatBudgetMs: Number(process.env.CHAT_BUDGET_MS) || 25000,
  // Se sobrar menos que isso depois da etapa 1, a etapa 2 é pulada
  minStage2Ms: Number(process.env.MIN_STAGE2_MS) || 5000,
  maxRecommendations: 4,
  // Mesmo limite do campo de texto do site
  maxMessageLength: 600,
  maxHistoryMessages: 8,
  rateLimitPerMinute: Number(process.env.RATE_LIMIT_PER_MINUTE) || 20,
  // "loopback": só confia no X-Forwarded-For quando o pedido vem do Flask na mesma máquina
  trustProxy: process.env.TRUST_PROXY || "loopback",
};

module.exports = config;