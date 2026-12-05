"""Camada de reserva de estoque dos pedidos (NAP+ x Mercado Pago).

Em vez de debitar o estoque no instante em que o pedido é criado, este módulo
só "reserva" as unidades por um tempo limitado (campo `reserved_until` dentro
do próprio pedido). O estoque de verdade (lá no Supabase) só é debitado
quando o pagamento é CONFIRMADO de fato — nunca antes disso.

Por isso, "quanto está reservado" nunca é guardado como um número solto em
algum lugar: ele é sempre CALCULADO, na hora, a partir dos pedidos que ainda
estão com status "Aguardando pagamento" e cuja reserva não expirou. Assim
esse número nunca pode ficar desatualizado/errado.
"""
from datetime import datetime, timedelta

STATUS_AGUARDANDO = "Aguardando pagamento"
STATUS_PAGO = "Pago"


class ReservaDeEstoque:
    """Reúne as operações de reserva/confirmação/liberação de estoque de um pedido.

    Recebe, prontos, os mesmos objetos que o app.py já usa para guardar pedidos
    (admin_data, o lock e a função de salvar em disco) e o catálogo de produtos
    (para debitar o estoque de verdade só na hora da confirmação).
    """

    def __init__(self, admin_data, lock, persist, catalog, minutos_reserva=30):
        self.admin_data = admin_data
        self.lock = lock
        self.persist = persist
        self.catalog = catalog
        self.minutos_reserva = minutos_reserva

    def _buscar_pedido(self, order_id):
        for order in self.admin_data.get("orders", []):
            if str(order.get("id")) == str(order_id):
                return order
        return None

    def reservar_estoque_pedido(self, order):
        """Registra o pedido com uma reserva temporária, SEM mexer no estoque do banco.

        `order` já deve vir pronto (id, cliente, linhas, total, status =
        "Aguardando pagamento"...) — esta função só acrescenta o prazo da
        reserva e grava o pedido na lista.
        """
        with self.lock:
            order["reserved_until"] = (
                datetime.now() + timedelta(minutes=self.minutos_reserva)
            ).isoformat(timespec="seconds")
            self.admin_data.setdefault("orders", []).insert(0, order)
            self.persist()
        return order

    def confirmar_pagamento_pedido(self, order_id):
        """Pagamento aprovado: debita o estoque de verdade e marca o pedido como Pago.

        É seguro chamar mais de uma vez para o mesmo pedido (ex.: o Mercado
        Pago reenviando o mesmo webhook): da segunda vez em diante, não faz
        nada — não debita o estoque de novo.
        """
        with self.lock:
            order = self._buscar_pedido(order_id)
            if order is None:
                raise ValueError(f"Pedido {order_id} não encontrado.")
            if order.get("status") == STATUS_PAGO:
                return order
            for line in order.get("lines", []):
                product = self.catalog.get(line["id"], fresh=True)
                if product is not None:
                    novo_estoque = max(0, product["stock"] - line["quantity"])
                    self.catalog.update(line["id"], {"stock": novo_estoque})
            order["status"] = STATUS_PAGO
            order["payment"] = "Mercado Pago"
            order.pop("reserved_until", None)
            self.persist()
        return order

    def liberar_reserva_pedido(self, order_id, motivo="Cancelado"):
        """Pagamento recusado, ou reserva expirada: libera o pedido.

        Não precisa devolver nada ao estoque do banco, porque ele nunca tinha
        sido debitado nesse pedido.
        """
        with self.lock:
            order = self._buscar_pedido(order_id)
            if order is None:
                raise ValueError(f"Pedido {order_id} não encontrado.")
            if order.get("status") == STATUS_PAGO:
                return order  # nunca cancela um pedido que já foi pago de verdade
            order["status"] = motivo
            order.pop("reserved_until", None)
            self.persist()
        return order

    def expirar_reservas_vencidas(self):
        """Verifica todos os pedidos pendentes e libera os que passaram do prazo.

        Não precisa de nenhum agendador externo rodando o tempo todo: basta
        chamar esta função sempre que calcularmos o estoque disponível
        (próximo método) — na prática, o efeito é o mesmo.
        """
        agora = datetime.now()
        liberados = []
        with self.lock:
            for order in self.admin_data.get("orders", []):
                if order.get("status") != STATUS_AGUARDANDO:
                    continue
                limite = order.get("reserved_until")
                if not limite:
                    continue
                try:
                    venceu = agora >= datetime.fromisoformat(limite)
                except ValueError:
                    continue
                if venceu:
                    order["status"] = "Cancelado (expirado)"
                    order.pop("reserved_until", None)
                    liberados.append(order["id"])
            if liberados:
                self.persist()
        return liberados

    def estoque_disponivel(self, product_id, estoque_total):
        """Quanto ainda pode ser vendido desse produto, descontando reservas ativas."""
        self.expirar_reservas_vencidas()
        agora = datetime.now()
        reservado = 0
        with self.lock:
            for order in self.admin_data.get("orders", []):
                if order.get("status") != STATUS_AGUARDANDO:
                    continue
                limite = order.get("reserved_until")
                if limite:
                    try:
                        if agora >= datetime.fromisoformat(limite):
                            continue
                    except ValueError:
                        pass
                for line in order.get("lines", []):
                    if str(line.get("id")) == str(product_id):
                        reservado += int(line.get("quantity", 0))
        return max(0, int(estoque_total) - reservado)


# Explicação didática:
# A classe recebe "emprestado", no __init__, o mesmo ADMIN_DATA, o mesmo _ADMIN_LOCK e a mesma _persist_admin que o app.py já usa. Isso é importante: ela não cria um "mundo paralelo" de dados — ela trabalha em cima dos mesmos pedidos que o painel admin já lê e mostra.
# Cada método que mexe nos dados usa with self.lock: — isso garante que, se duas coisas tentarem mudar um pedido ao mesmo tempo (ex.: o webhook do Mercado Pago chegando bem na hora que a reserva está expirando), elas acontecem uma de cada vez, nunca ao mesmo tempo.
# confirmar_pagamento_pedido e liberar_reserva_pedido verificam primeiro se o pedido já está "Pago" antes de fazer qualquer coisa — essa é a proteção contra duas situações da vida real: o Mercado Pago pode reenviar a mesma notificação de webhook mais de uma vez, e nunca pode acontecer de um pedido já pago ser "cancelado" por engano depois.
# Repare que estoque_disponivel chama expirar_reservas_vencidas() sozinha, no começo — ou seja, toda vez que a loja for mostrar "quantas unidades restam", o sistema automaticamente já limpa qualquer reserva vencida antes de calcular. Isso cobre a regra dos 30 minutos sem precisar de nenhum processo rodando separado em segundo plano.