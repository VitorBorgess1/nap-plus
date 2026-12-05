// Chamadas à API do Google Gemini

const ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models";

class GeminiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "GeminiError";
    this.status = status;
  }
}

// Converte o texto do modelo em objeto, removendo ```json ... ``` se vier
function parseJsonText(text) {
  const clean = String(text).replace(/```json|```/gi, "").trim();
  try {
    return JSON.parse(clean);
  } catch {
    const start = clean.indexOf("{");
    const end = clean.lastIndexOf("}");
    if (start >= 0 && end > start) return JSON.parse(clean.slice(start, end + 1));
    throw new GeminiError("O Gemini não devolveu um JSON válido.");
  }
}

// fetchImpl pode ser trocado nos testes para não acessar a internet.
// timeoutMs: tempo máximo de cada chamada.
// retryDelayMs: espera antes de tentar de novo quando dá 503 ou 429.
// minAttemptMs: com deadline, só tenta de novo se sobrar pelo menos esse tempo.
function createGeminiClient({ apiKey, model, fallbackModel, timeoutMs = 20000, retryDelayMs = 1500, minAttemptMs = 1500, fetchImpl = fetch }) {
  async function callModel(modelName, { system, contents, temperature, schema }, limitMs = timeoutMs) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), Math.max(1, Math.min(timeoutMs, limitMs))); // usa o menor entre o timeout e o tempo que sobra
    try {
      const response = await fetchImpl(`${ENDPOINT}/${modelName}:generateContent`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-goog-api-key": apiKey,
        },
        body: JSON.stringify({
          systemInstruction: { parts: [{ text: system }] },
          contents,
          generationConfig: {
            responseMimeType: "application/json",
            // Com o schema o Gemini devolve exatamente os campos que esperamos
            ...(schema ? { responseSchema: schema } : {}),
            temperature,
          },
        }),
        signal: controller.signal,
      });
      if (!response.ok) {
        const body = (await response.text()).slice(0, 300);
        throw new GeminiError(`Gemini respondeu HTTP ${response.status}: ${body}`, response.status);
      }
      const data = await response.json();
      const parts = data?.candidates?.[0]?.content?.parts || [];
      const text = parts.filter((p) => p.text && !p.thought).map((p) => p.text).join(""); // ignora as partes de "pensamento" do modelo
      if (!text) throw new GeminiError("Resposta vazia do Gemini (possível bloqueio de segurança).");
      return parseJsonText(text);
    } catch (err) {
      if (err.name === "AbortError") throw new GeminiError("Tempo esgotado ao chamar o Gemini.", 408);
      throw err;
    } finally {
      clearTimeout(timer);
    }
  }

  // Tenta mais uma vez quando o modelo está sobrecarregado (503) ou no limite (429).
  // left() retorna quanto tempo ainda sobra (Infinity se não houver deadline).
  async function callWithRetry(modelName, args, left) {
    try {
      return await callModel(modelName, args, left());
    } catch (err) {
      if (err.status !== 503 && err.status !== 429) throw err;
      if (left() < retryDelayMs + minAttemptMs) throw err;
      console.warn(`[IA-NAP] Modelo "${modelName}" sobrecarregado (HTTP ${err.status}); tentando de novo...`);
      await new Promise((resolve) => setTimeout(resolve, retryDelayMs));
      return await callModel(modelName, args, left());
    }
  }

  // Erro de chave inválida não adianta tentar em outro modelo
  const canFallback = (err) => !err.status || [404, 408, 429, 500, 502, 503, 504].includes(err.status);

  return {
    // deadline (opcional): horário limite em ms. Novas tentativas e modelo reserva respeitam esse limite.
    async generateJson({ system, contents, temperature = 0.2, schema, deadline }) {
      if (!apiKey) throw new GeminiError("GEMINI_API_KEY não configurada no .env da IA-NAP.", 503);
      const left = () => (Number.isFinite(deadline) ? deadline - Date.now() : Infinity);
      try {
        return await callWithRetry(model, { system, contents, temperature, schema }, left);
      } catch (err) {
        console.warn(`[IA-NAP] Falha no modelo "${model}": ${err.message}`);
        if (fallbackModel && fallbackModel !== model && canFallback(err) && left() >= minAttemptMs) {
          try {
            return await callModel(fallbackModel, { system, contents, temperature, schema }, left());
          } catch (err2) {
            console.warn(`[IA-NAP] Falha no modelo reserva "${fallbackModel}": ${err2.message}`);
            throw err2;
          }
        }
        throw err;
      }
    },
  };
}

module.exports = { createGeminiClient, GeminiError, parseJsonText };