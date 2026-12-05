// Limpa a descrição que vem do banco antes de mostrar ao cliente.
// Tira anotações internas (código da loja, observações da equipe) e ajusta o formato de planilha.
// Não adiciona nenhuma informação nova.

// Frases que contêm algum desses trechos são removidas
const INTERNAL_SENTENCE_PATTERNS = [
  /fict[íi]ci/i,
  /cat[áa]logo fornecido/i,
  /fornecid[oa] pela equipe/i,
  /n[ãa]o informad[oa]s?/i,
  /\bc[óo]d\.?\s*(?:da\s*)?loja\b/i,
];

// Ex.: "Cód. loja 900639 (vendido como ...)"
const STORE_CODE = /C[óo]d\.?\s*(?:da\s*)?loja\s*:?\s*[\w-]+(?:\s*\([^)]*\))?\.?/gi;

function friendly(sentence) {
  let s = sentence.trim();
  s = s.replace(/^Linha:\s*/i, "Linha ");
  s = s.replace(/^Uso\s*\/\s*superf[íi]cies:\s*/i, "Indicada para ");
  s = s.replace(/\b(?:Exterior e interior|Interior e exterior|Externas? e internas?|Internas? e externas?)\b/gi, "áreas externas e internas");
  s = s.replace(/\bExterior\b/g, "áreas externas").replace(/\bInterior\b/g, "áreas internas");
  s = s.replace(/\bExterna?s\b/g, "áreas externas").replace(/\bInterna?s\b/g, "áreas internas");
  return s;
}

function cleanDescription(raw) {
  const text = String(raw || "").replace(STORE_CODE, " ");
  const sentences = text
    .split(/(?<=[.!?])\s+/)
    .map((s) => s.trim())
    .filter((s) => s && !INTERNAL_SENTENCE_PATTERNS.some((p) => p.test(s)))
    .map(friendly)
    .map((s) => (/[.!?]$/.test(s) ? s : s + "."));
  return sentences.join(" ").replace(/\s+/g, " ").trim();
}

module.exports = { cleanDescription };
