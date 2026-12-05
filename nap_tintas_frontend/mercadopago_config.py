"""Configuração do Mercado Pago, lida do .env.

Se faltar alguma variável, mostra um aviso no console e o pagamento online fica desligado.
"""
import os

MP_ACCESS_TOKEN = (os.environ.get("MP_ACCESS_TOKEN") or "").strip()
MP_WEBHOOK_SECRET = (os.environ.get("MP_WEBHOOK_SECRET") or "").strip()
APP_BASE_URL = (os.environ.get("APP_BASE_URL") or "").strip().rstrip("/")

# Só muda nos testes, para apontar para um servidor falso
MP_API_BASE_URL = (os.environ.get("MP_API_BASE_URL") or "https://api.mercadopago.com").strip().rstrip("/")

MP_WEBHOOK_PATH = "/api/payments/webhook"
MP_RETURN_PATH = "/pagamento/retorno"

MP_IS_TEST_TOKEN = MP_ACCESS_TOKEN.startswith("TEST-")
MP_CONFIGURED = bool(MP_ACCESS_TOKEN and MP_WEBHOOK_SECRET and APP_BASE_URL)


def notification_url():
    """URL do webhook (é ela que vai no painel do Mercado Pago)."""
    return f"{APP_BASE_URL}{MP_WEBHOOK_PATH}" if APP_BASE_URL else ""


def return_url():
    """Para onde o cliente volta depois de pagar."""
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
    print("[NAP+] AVISO: APP_BASE_URL deveria começar com https:// (o Mercado Pago exige HTTPS "
          "fora do localhost).")
