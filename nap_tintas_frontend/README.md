# NAP Tintas — Site e painel (Flask)

Site, checkout e painel administrativo da NAP Tintas. O backend é Flask, o catálogo fica no Supabase e o pagamento é feito pelo Mercado Pago.

## Estrutura

```text
nap_tintas_frontend/
├── app.py                  rotas do site, APIs e painel admin
├── catalog.py              leitura e gravação do catálogo (Supabase ou JSON)
├── estoque_reserva.py      reserva de estoque dos pedidos
├── mercadopago_client.py   chamadas à API do Mercado Pago
├── mercadopago_config.py   configuração do Mercado Pago (.env)
├── requirements.txt
├── data/                   products.json (só para dev) e admin_data.json (não versionado)
├── IA-NAP/                 serviço da assistente (Node.js + Gemini)
├── tests/                  testes automatizados
├── templates/
│   ├── base.html
│   ├── index.html, products.html, checkout.html, login.html
│   ├── admin.html, admin_login.html, pagamento_retorno.html
│   └── partials/           menu, logo, ícones e macros
└── static/
    ├── css/                style.css (site) e admin.css (painel)
    └── js/                 common.js, app.js, products.js, checkout.js, login.js, admin.js, admin-login.js
```

## Como rodar

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # Linux/macOS

pip install -r requirements.txt
cp IA-NAP/.env.example IA-NAP/.env
python app.py
```

Depois acesse http://127.0.0.1:5000.

No `IA-NAP/.env` preencha pelo menos `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_SERVICE_KEY`, `ADMIN_EMAILS` e `SECRET_KEY`. O Flask lê esse mesmo arquivo (um `.env` na pasta `nap_tintas_frontend` tem prioridade), então o site e a IA usam o mesmo catálogo.

Para o pagamento online, copie `.env.example` para `.env` e preencha as variáveis do Mercado Pago (ver seção abaixo).

Para a assistente funcionar, o serviço `IA-NAP` também precisa estar rodando (veja `IA-NAP/README.md`). Sem ele o resto do site funciona normalmente.

### Testes

```bash
python -m unittest discover -s tests -v
```

Os testes usam um Supabase e um Mercado Pago falsos, então não precisam de internet nem de chave. O teste de XSS do front roda o JavaScript com Node; se o Node não estiver instalado ele é pulado.

## Catálogo (Supabase)

O `catalog.py` é o único lugar que lê ou grava produtos. Ele funciona igual ao `IA-NAP/product-repository.js`, então site, painel e IA veem os mesmos produtos.

- `PRODUCTS_SOURCE=supabase` (padrão): usa o banco. Sem `SUPABASE_URL`/`SUPABASE_KEY` o app não sobe.
- `PRODUCTS_SOURCE=json`: usa `data/products.json`, para testar sem banco.

As colunas podem estar em português ou inglês (`nome`/`name`, `preco`/`price`...). O estoque é lido nesta ordem:

1. tabela de estoque (`SUPABASE_STOCK_TABLE`, colunas `produto_id` e `quantidade`);
2. coluna de estoque do próprio produto;
3. `SUPABASE_UNTRACKED_STOCK` (padrão 100) quando não há nenhum registro. Use `0` para esconder esses produtos.

O servidor guarda o catálogo em cache por `SUPABASE_CACHE_SECONDS` (padrão 3 s) e a página de produtos recarrega a cada 15 s, então mudanças feitas direto no Supabase aparecem sozinhas.

Se algum produto não aparecer, entre no painel e abra `/api/admin/catalog-check`: ele mostra o motivo de cada item (inativo, estoque 0, sem registro). Causas comuns são falta de policy de SELECT (RLS) ou tabela não exposta na Data API.

### APIs usadas pelo site

| Rota | Descrição |
|---|---|
| `GET /api/products` | produtos com estoque disponível |
| `GET /api/products/<id>` | um produto |
| `POST /api/recommend` | recomendação por palavras-chave |
| `POST /api/ai/chat` | repassa a mensagem para a IA-NAP |
| `POST /api/payment` | cria o pedido e inicia o pagamento |
| `POST /api/payments/webhook` | notificações do Mercado Pago |

## Pedidos e pagamento

1. O `/api/payment` valida o carrinho, confere o estoque disponível e cria o pedido como **Aguardando pagamento**.
2. As unidades ficam **reservadas por 30 minutos** (`estoque_reserva.py`). O estoque do Supabase ainda não muda.
3. É criada uma order no Mercado Pago e o cliente é redirecionado para o checkout.
4. O Mercado Pago chama o webhook. O servidor valida a assinatura, consulta o status da order na API e:
   - `processed`: debita o estoque e marca o pedido como **Pago**;
   - `failed`/`canceled`: libera a reserva.
5. Reservas vencidas são canceladas automaticamente na próxima consulta de estoque.

O CPF/CNPJ é validado mas não é salvo. Dados de cartão nunca passam pelo nosso servidor.

Sem as variáveis do Mercado Pago no `.env`, o pedido é criado e reservado normalmente e o pagamento é combinado com o cliente por fora (status alterado no painel).

### Configurar o Mercado Pago (teste)

| Variável | Onde pegar |
|---|---|
| `MP_ACCESS_TOKEN` | Suas integrações > app > Credenciais de teste (começa com `TEST-`) |
| `MP_WEBHOOK_SECRET` | Suas integrações > app > Webhooks |
| `APP_BASE_URL` | URL pública do servidor (em teste local, a do ngrok) |

No painel do Mercado Pago, configure o webhook do tipo **Order** apontando para `APP_BASE_URL/api/payments/webhook`.

Limitação conhecida: a reserva é segura dentro de um processo do Flask. Para rodar vários processos seria preciso mover essa lógica para o banco.

## Painel administrativo (`/admin`)

- **Produtos e estoque**: gravados direto no Supabase (precisa de `SUPABASE_SERVICE_KEY` ou de policies de escrita).
- **Pedidos, ordens de compra, expedições e fornecedores**: cadastros salvos em `data/admin_data.json` (ou no caminho de `ADMIN_DATA_FILE`). Esse arquivo não vai para o git; faça backup.

### Login do admin

O login é validado no **Supabase Auth** pelo servidor. Pode entrar quem estiver em `ADMIN_EMAILS` (separados por vírgula) ou tiver `app_metadata.role = "admin"` no Supabase. Os usuários são criados no painel do Supabase (Authentication > Users).

- Sem login, `/admin` redireciona e `/api/admin/*` responde `401`.
- Conta válida sem permissão recebe `403`.
- Limite de 5 tentativas erradas por IP a cada 5 minutos.
- Sessão de 8 h, cookie `HttpOnly` e `SameSite=Lax`, e bloqueio de requisições vindas de outra origem.
- Em produção use HTTPS, `SESSION_COOKIE_SECURE=1` e uma `SECRET_KEY` fixa.

## Segurança

- Todo texto colocado com `innerHTML` passa por `escapeHtml()`; imagens por `safeImageUrl()` e ícones por `safeIconName()` (em `common.js`). Não usamos `onclick=` inline.
- O Flask envia `Content-Security-Policy` (`script-src 'self'`), `X-Frame-Options: DENY` e `nosniff`.
- O backend valida tamanho e formato de todos os campos de produtos, pedidos e mensagens da IA.
- `.env` e `data/admin_data.json` estão no `.gitignore`. O debug só liga com `FLASK_DEBUG=1`.

## Login do cliente (`/login`)

Por enquanto é só a tela: não existe cadastro de clientes no backend. O `login.js` valida os campos e guarda o cliente no navegador (`localStorage` com "Lembrar acesso", senão `sessionStorage`). "Esqueci minha senha" e "Criar conta" mostram só um aviso.

## Ícones e layout

- Os ícones são da biblioteca [Lucide](https://lucide.dev) (licença ISC) e ficam em `templates/partials/_icons.html`. Para usar: `{{ icon('nome') }}` no Jinja ou `icon("nome")` no JS. Para adicionar um novo, copie o `<symbol id="i-nome">` do site do Lucide para esse arquivo.
- O menu fica em `partials/_header.html` e a logo em `partials/_logo.html`; os dois são usados em todas as páginas.
