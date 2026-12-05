"""Cliente da Orders API do Mercado Pago (Checkout Pro).

As credenciais são recebidas por parâmetro, o módulo não lê o .env.
Assim dá para testar apontando para um servidor falso.
"""
import hashlib
import hmac
import json
import urllib.error
import urllib.request
import uuid


class MercadoPagoError(Exception):
    """Qualquer erro ao falar com a API do Mercado Pago."""


def criar_order(*, api_base_url, access_token, external_reference, payer_email,
                lines, success_url, failure_url, pending_url, timeout=15):
    """Cria a order e retorna {"id": ..., "checkout_url": ...}.

    `lines` é a lista de itens do pedido: [{"id", "name", "quantity", "subtotal"}, ...]
    """
    items = []
    for line in lines:
        quantidade = int(line["quantity"])
        preco_unitario = round(float(line["subtotal"]) / quantidade, 2)
        items.append({
            "title": str(line["name"])[:256],
            "unit_price": f"{preco_unitario:.2f}",
            "quantity": quantidade,
        })
    total_amount = round(sum(float(line["subtotal"]) for line in lines), 2)

    # A API pede os valores como texto ("200.00").
    # A URL do webhook é configurada no painel do Mercado Pago, não vai no payload.
    payload = {
        "type": "online",
        "processing_mode": "manual",
        "total_amount": f"{total_amount:.2f}",
        "external_reference": str(external_reference),
        "payer": {"email": payer_email},
        "items": items,
        "config": {
            "online": {
                "success_url": success_url,
                "failure_url": failure_url,
                "pending_url": pending_url,
                "auto_return": "approved",
            }
        },
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {access_token}",
        "X-Idempotency-Key": str(uuid.uuid4()),  # evita order duplicada se a requisição for repetida
    }
    req = urllib.request.Request(f"{api_base_url}/v1/orders", data=json.dumps(payload).encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            resposta = json.loads(res.read())
    except urllib.error.HTTPError as e:
        detalhe = e.read().decode("utf-8", errors="replace")
        raise MercadoPagoError(f"Mercado Pago recusou a order ({e.code}): {detalhe}") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise MercadoPagoError(f"Não foi possível falar com o Mercado Pago: {e}") from e

    checkout_url = resposta.get("checkout_url")
    order_id = resposta.get("id")
    if not checkout_url or not order_id:
        raise MercadoPagoError(f"Resposta inesperada do Mercado Pago: {resposta}")
    return {"id": order_id, "checkout_url": checkout_url}


def validar_assinatura_webhook(*, x_signature, x_request_id, data_id, secret):
    """Confere se o webhook veio mesmo do Mercado Pago.

    Recalcula o HMAC-SHA256 com o segredo do painel e compara com o cabeçalho X-Signature.
    """
    if not x_signature or not secret or not data_id:
        return False

    partes = {}
    for pedaco in x_signature.split(","):
        if "=" in pedaco:
            chave, valor = pedaco.split("=", 1)
            partes[chave.strip()] = valor.strip()

    ts = partes.get("ts")
    v1_recebido = partes.get("v1")
    if not ts or not v1_recebido:
        return False

    manifest = f"id:{data_id.lower()};request-id:{x_request_id or ''};ts:{ts};"
    v1_calculado = hmac.new(secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(v1_calculado, v1_recebido)


def consultar_order(*, api_base_url, access_token, order_id, timeout=15):
    """Busca o status atual da order na API (GET /v1/orders/{id})."""
    headers = {"Authorization": f"Bearer {access_token}"}
    req = urllib.request.Request(f"{api_base_url}/v1/orders/{order_id}", headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.loads(res.read())
    except urllib.error.HTTPError as e:
        detalhe = e.read().decode("utf-8", errors="replace")
        raise MercadoPagoError(f"Mercado Pago recusou a consulta da order ({e.code}): {detalhe}") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise MercadoPagoError(f"Não foi possível consultar a order no Mercado Pago: {e}") from e
