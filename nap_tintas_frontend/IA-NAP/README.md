# IA-NAP — Assistente de vendas do NAP+

Serviço em Node.js, separado do Flask, que usa a API do Google Gemini para recomendar produtos da NAP Tintas.

A assistente interpreta o que o cliente precisa, busca no catálogo real (Supabase), só oferece produtos com estoque e não inventa produto, preço nem estoque. Assuntos fora do contexto da loja recebem uma resposta padrão.

## Como funciona

```text
Cliente → app.js → Flask (POST /api/ai/chat) → IA-NAP (POST /api/chat)
    1) o Gemini interpreta a mensagem e devolve um JSON com a necessidade
    2) product-search.js busca no catálogo e confere o estoque
    3) o Gemini escreve a resposta usando só os produtos encontrados
→ Flask → app.js
```

Quem decide se o produto existe, se tem estoque e qual o preço é o código (`product-search.js` e `product-repository.js`), não o Gemini. Antes de devolver a resposta, o `nap-ai.js` ainda confere se os preços citados batem com o catálogo e se não há links; se algo estiver errado, usa uma mensagem padrão.

## Arquivos

| Arquivo | O que faz |
|---|---|
| `server.js` | servidor Express (`POST /api/chat` e `GET /health`) |
| `nap-ai.js` | fluxo da conversa (interpretar → buscar → responder) |
| `prompts.js` | prompts e schemas enviados ao Gemini |
| `gemini-client.js` | chamadas ao Gemini, com nova tentativa e modelo reserva |
| `product-search.js` | pontuação de compatibilidade, estoque e orçamento |
| `product-repository.js` | leitura dos produtos (Supabase ou JSON) |
| `product-text.js` | limpa anotações internas da descrição dos produtos |
| `config.js` | configurações lidas do `.env` |
| `inspecionar-banco.js` | mostra como estão as tabelas e como a IA vê cada produto |
| `products-test.json` | catálogo usado quando não há `data/products.json` |
| `tests/` | testes automatizados |

## Instalar e rodar

Precisa do Node.js 18 ou mais novo.

```bash
cd IA-NAP
npm install
cp .env.example .env    # preencha GEMINI_API_KEY e as variáveis do Supabase
npm start
```

Se estiver tudo certo, aparece `IA-NAP no ar em http://127.0.0.1:3001`. Com o Flask rodando (`python app.py`), a seção da assistente na página inicial já funciona.

A chave do Gemini é criada em https://aistudio.google.com/apikey e fica só no `.env`. Ela nunca vai para o navegador nem para o GitHub.

## Testes

```bash
npm test             # usa um Gemini falso, não precisa de internet
npm run test:live    # usa o Gemini de verdade (gasta cota)
```

O `npm test` cobre recomendação simples, umidade, mofo, área externa, orçamento, cor, pergunta incompleta, produto sem estoque, assunto fora do contexto, injeção de prompt, limite de requisições e leitura do Supabase.

Teste manual com o servidor rodando:

```bash
curl -X POST http://127.0.0.1:3001/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"Minha parede do quarto está com muita umidade.","history":[]}'
```

Para conferir o banco: `node inspecionar-banco.js` (ou `node inspecionar-banco.js cores`).

## Catálogo

Por padrão `PRODUCTS_SOURCE=supabase`. O Flask lê o mesmo `IA-NAP/.env`, então o que o admin altera no site é o que a IA enxerga (com cache de `SUPABASE_CACHE_SECONDS`, padrão 3 s). Com `PRODUCTS_SOURCE=json` a IA lê `data/products.json`.

## Formato da API

Requisição para `/api/ai/chat` (Flask) ou `/api/chat` (IA-NAP):

```json
{ "message": "texto do cliente", "history": [{ "role": "user", "text": "..." }, { "role": "assistant", "text": "..." }] }
```

Resposta:

```json
{
  "message": "resposta para o cliente",
  "products": [],
  "unavailable": [],
  "needs_more_information": false
}
```

`products` traz só produtos com estoque; `unavailable` traz os compatíveis que estão sem estoque.
