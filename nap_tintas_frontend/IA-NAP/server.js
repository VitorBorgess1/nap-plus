// Servidor da IA. O Flask chama POST /api/chat.
// Para rodar: npm start (http://127.0.0.1:3001)
const express = require("express");
const config = require("./config");
const { createGeminiClient } = require("./gemini-client");
const { createProductRepository } = require("./product-repository");
const { createNapAI } = require("./nap-ai");

function createApp(ai, cfg = config) {
  const app = express();
  // O Flask repassa o IP do visitante em X-Forwarded-For; com isso req.ip fica com o IP real
  app.set("trust proxy", cfg.trustProxy ?? "loopback");
  app.use(express.json({ limit: "20kb" }));

  // CORS
  app.use((req, res, next) => {
    const origin = req.headers.origin;
    if (origin && cfg.allowedOrigins.includes(origin)) {
      res.setHeader("Access-Control-Allow-Origin", origin);
      res.setHeader("Vary", "Origin");
      res.setHeader("Access-Control-Allow-Headers", "Content-Type");
      res.setHeader("Access-Control-Allow-Methods", "POST, GET, OPTIONS");
    }
    if (req.method === "OPTIONS") return res.sendStatus(204);
    next();
  });

  // Limite de pedidos por IP
  const hits = new Map();
  const cleaner = setInterval(() => {
    const now = Date.now();
    for (const [ip, list] of hits) {
      if (!list.some((t) => now - t < 60000)) hits.delete(ip);
    }
  }, 60000);
  cleaner.unref(); // não segura o processo aberto
  app.use("/api/chat", (req, res, next) => {
    const now = Date.now();
    const list = (hits.get(req.ip) || []).filter((t) => now - t < 60000);
    if (list.length >= cfg.rateLimitPerMinute) {
      res.setHeader("Retry-After", Math.max(1, Math.ceil((60000 - (now - list[0])) / 1000)));
      return res.status(429).json({ message: "Muitas mensagens em pouco tempo. Aguarde um instante e tente novamente." });
    }
    list.push(now);
    hits.set(req.ip, list);
    next();
  });

  app.get("/health", (req, res) => res.json({ ok: true, gemini_key_configured: Boolean(cfg.geminiApiKey) }));

  app.post("/api/chat", async (req, res) => {
    try {
      const { message, history } = req.body || {};
      const result = await ai.chat({ message, history });
      res.json(result);
    } catch (err) {
      if (err.status === 400) return res.status(400).json({ message: "Escreva uma mensagem para a assistente." });
      console.error("[IA-NAP] Erro:", err.message);
      const status = err.status === 503 ? 503 : 502;
      res.status(status).json({ message: "A assistente inteligente está indisponível no momento. Tente novamente em instantes." });
    }
  });

  return app;
}

// Só sobe o servidor quando executado direto (nos testes o arquivo é só importado)
if (require.main === module) {
  const llm = createGeminiClient({
    apiKey: config.geminiApiKey,
    model: config.geminiModel,
    fallbackModel: config.geminiFallbackModel,
  });
  const repository = createProductRepository(config);
  const ai = createNapAI({ llm, repository, config });
  if (!config.geminiApiKey) console.warn("Aviso: GEMINI_API_KEY não encontrada. Crie o arquivo .env (veja .env.example).");
  createApp(ai).listen(config.port, "127.0.0.1", () =>
    console.log(`IA-NAP no ar em http://127.0.0.1:${config.port} (modelo: ${config.geminiModel})`)
  );
}

module.exports = { createApp };
