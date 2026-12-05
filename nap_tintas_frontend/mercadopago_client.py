"""Cliente HTTP para a Orders API do Mercado Pago (Checkout Pro).

Faz uma única coisa: cria uma Order e devolve o link do checkout hospedado
(checkout_url) para onde o cliente deve ser redirecionado. Usa urllib (biblioteca
padrão do Python), do mesmo jeito que o app.py já usa para falar com o Supabase
Auth — sem precisar adicionar nenhuma dependência nova no requirements.txt.

Este módulo não lê nada do ambiente (.env) sozinho: recebe tudo pronto
(access_token, api_base_url...) de quem o chama. É isso que permite testá-lo
sozinho, apontando para um "Mercado Pago de mentirinha" nos testes.
"""
import json
import urllib.error
import urllib.request
import uuid
import hashlib
import hmac


class MercadoPagoError(Exception):
    """Erro ao falar com a API do Mercado Pago (rede, autenticação, payload...)."""


def criar_order(*, api_base_url, access_token, external_reference, payer_email,
                 lines, success_url, failure_url, pending_url, notification_url=None, timeout=15):
    """Cria uma Order de Checkout Pro e devolve {"id": ..., "checkout_url": ...}.

    `lines` segue o mesmo formato já usado no pedido salvo em admin_data.json:
    [{"id": ..., "name": ..., "quantity": ..., "subtotal": ...}, ...]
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

    config = {
        "online": {
            "success_url": success_url,
            "failure_url": failure_url,
            "pending_url": pending_url,
            "auto_return": "approved",
        }
    }
    # A URL de notificação (webhook) NÃO vai mais aqui: a Orders API não aceita
    # esse campo no payload. Ela é configurada uma única vez, direto no painel
    # do Mercado Pago (Webhooks > Configurar notificações) — ver Etapa 4.

    payload = {
        "type": "online",
        "processing_mode": "manual",
        "total_amount": f"{total_amount:.2f}",
        "external_reference": str(external_reference),
        "payer": {"email": payer_email},
        "items": items,
        "config": config,
    }

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {access_token}",
        "X-Idempotency-Key": str(uuid.uuid4()),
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

#Explicação didática:
# X-Idempotency-Key: um "código único de tentativa", gerado na hora (uuid.uuid4()). Ele existe para o caso de a internet falhar bem na hora da resposta — se o seu código tentar de novo com a mesma chave, o Mercado Pago sabe que é a mesma tentativa e não cria uma order duplicada.
# total_amount e unit_price são strings (ex.: "200.00"), não números — é assim que a Orders API exige, e o total_amount precisa bater exatamente com a soma dos itens, por isso calculamos tudo a partir das mesmas lines.
# Erros de rede (sem internet, timeout) e erros de resposta (Mercado Pago recusou) viram sempre o mesmo tipo de erro, MercadoPagoError — assim quem usa essa função (o app.py) só precisa saber tratar um tipo de problema.

def validar_assinatura_webhook(*, x_signature, x_request_id, data_id, secret):
    """
    Confirma que uma notificação de webhook realmente veio do Mercado Pago,
    recalculando a assinatura com a chave secreta configurada no painel e
    comparando com o que veio no cabeçalho X-Signature.

    Nunca confiamos apenas no corpo da notificação: só agimos sobre um
    pagamento depois de validar a assinatura E consultar a order de verdade
    (função consultar_order, abaixo).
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
    v1_calculado = hmac.new(
        secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    print(f"[NAP+][debug] data_id={data_id!r} x_request_id={x_request_id!r} ts={ts!r}")
    print(f"[NAP+][debug] manifest={manifest!r}")
    print(f"[NAP+][debug] v1_recebido={v1_recebido}")
    print(f"[NAP+][debug] v1_calculado={v1_calculado}")
    print(f"[NAP+][debug] secret_len={len(secret)}")

    # compare_digest evita um tipo de ataque de "timing" na comparação.
    return hmac.compare_digest(v1_calculado, v1_recebido)


def consultar_order(*, api_base_url, access_token, order_id, timeout=15):
    """
    Consulta o status real de uma order direto na API do Mercado Pago
    (GET /v1/orders/{id}). É essa consulta autenticada, e não o conteúdo
    do webhook nem o redirecionamento do navegador, que confirma de fato
    se o pagamento foi aprovado.
    """
    headers = {"Authorization": f"Bearer {access_token}"}
    req = urllib.request.Request(
        f"{api_base_url}/v1/orders/{order_id}", headers=headers, method="GET"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.loads(res.read())
    except urllib.error.HTTPError as e:
        detalhe = e.read().decode("utf-8", errors="replace")
        raise MercadoPagoError(
            f"Mercado Pago recusou a consulta da order ({e.code}): {detalhe}"
        ) from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise MercadoPagoError(
            f"Não foi possível consultar a order no Mercado Pago: {e}"
        ) from e

    #validar_assinatura_webhook reconstrói, do zero, a mesma "conta matemática" (HMAC-SHA256) que o Mercado Pago usou para gerar a assinatura, usando nosso MP_WEBHOOK_SECRET. Se o resultado bater com o que veio no cabeçalho, sabemos que quem mandou a notificação tem a chave secreta certa — ou seja, é realmente o Mercado Pago. Se alguém tentasse forjar uma notificação falsa de "pagamento aprovado", essa conta não ia bater, e descartamos a notificação.
    # consultar_order é o nosso "vai lá e confere com as próprias mãos": mesmo que a assinatura seja válida, nunca confiamos no status que vem dentro da notificação — vamos direto na fonte (API do Mercado Pago) perguntar qual é o status atual daquele pedido.