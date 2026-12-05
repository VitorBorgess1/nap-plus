"""Configuração da integração com o Mercado Pago (Checkout Pro via Orders API).

Lê as credenciais e parâmetros do .env. Nenhum valor sensível tem um "default"
que finja funcionar: se faltar algo essencial, a aplicação avisa no console
e a integração fica bloqueada — em vez de rodar silenciosamente com dado errado.

Este módulo não faz nenhuma chamada de rede: só organiza e valida configuração.
"""
import os

MP_ACCESS_TOKEN = (os.environ.get("MP_ACCESS_TOKEN") or "").strip()
MP_WEBHOOK_SECRET = (os.environ.get("MP_WEBHOOK_SECRET") or "").strip()
APP_BASE_URL = (os.environ.get("APP_BASE_URL") or "").strip().rstrip("/")

# Endereço da API do Mercado Pago. Só é trocado em teste automatizado, para
# apontar para um "Mercado Pago de mentirinha" local, em vez do servidor real.
MP_API_BASE_URL = (os.environ.get("MP_API_BASE_URL") or "https://api.mercadopago.com").strip().rstrip("/")

# Caminhos fixos das rotas que ainda vamos criar nas próximas etapas.
MP_WEBHOOK_PATH = "/api/payments/webhook"
MP_RETURN_PATH = "/pagamento/retorno"

# Um Access Token de teste do Mercado Pago sempre começa com "TEST-".
MP_IS_TEST_TOKEN = MP_ACCESS_TOKEN.startswith("TEST-")

# Só consideramos a integração "pronta para uso" se tivermos as 3 peças.
MP_CONFIGURED = bool(MP_ACCESS_TOKEN and MP_WEBHOOK_SECRET and APP_BASE_URL)


def notification_url():
    """URL que o Mercado Pago vai chamar para avisar sobre mudanças de pagamento."""
    return f"{APP_BASE_URL}{MP_WEBHOOK_PATH}" if APP_BASE_URL else ""


def return_url():
    """URL para onde o cliente volta depois do checkout hospedado do Mercado Pago."""
    return f"{APP_BASE_URL}{MP_RETURN_PATH}" if APP_BASE_URL else ""


if not MP_ACCESS_TOKEN:
    print("[NAP+] AVISO: MP_ACCESS_TOKEN não definido. A integração com o Mercado Pago ficará bloqueada.")
elif not (MP_ACCESS_TOKEN.startswith("TEST-") or MP_ACCESS_TOKEN.startswith("APP_USR-")):
    print("[NAP+] AVISO: MP_ACCESS_TOKEN não parece um Access Token válido do Mercado Pago "
          "(deveria começar com TEST- ou APP_USR-).")

if not MP_WEBHOOK_SECRET:
    print("[NAP+] AVISO: MP_WEBHOOK_SECRET não definido. Não será possível validar a assinatura "
          "dos webhooks do Mercado Pago (eles serão recusados por segurança).")

if not APP_BASE_URL:
    print("[NAP+] AVISO: APP_BASE_URL não definido. Defina a URL pública do servidor "
          "(em testes locais, a gerada pelo ngrok) para montar os links de retorno e notificação.")
elif not APP_BASE_URL.startswith("https://") and "localhost" not in APP_BASE_URL and "127.0.0.1" not in APP_BASE_URL:
    print("[NAP+] AVISO: APP_BASE_URL deveria começar com https:// — o Mercado Pago exige HTTPS "
          "para back_urls e notification_url fora do localhost.")


# Esse módulo só lê variáveis de ambiente — não existe nenhuma chamada HTTP aqui. É só "organização + validação", por isso dá pra testar sem internet e sem mexer no Flask. 
# MP_CONFIGURED é um booleano simples que o resto do código vai consultar para saber "posso tentar criar uma Order agora, ou falta configurar algo?". Isso evita espalhar if MP_ACCESS_TOKEN and MP_WEBHOOK_SECRET and ... em vários lugares do app.py.
# notification_url() e return_url() já deixam prontas as duas URLs que vamos usar de verdade nas Etapas 3 e 4, quando criarmos a Order e o endpoint de webhook. Os caminhos (/api/payments/webhook e /pagamento/retorno) já ficam definidos aqui, num lugar só.
# Segue exatamente o mesmo padrão de avisos que o app.py já usa hoje para SECRET_KEY e SUPABASE_URL (prints no console, nunca travando o processo todo).