"""Reserva de estoque dos pedidos.

Quando o pedido é criado, as unidades ficam só reservadas por um tempo (campo
`reserved_until`). O estoque no Supabase só é debitado quando o pagamento é confirmado.

O total reservado não fica salvo em lugar nenhum: é calculado na hora a partir dos
pedidos "Aguardando pagamento" que ainda estão dentro do prazo.
"""
from datetime import datetime, timedelta

STATUS_AGUARDANDO = "Aguardando pagamento"
STATUS_PAGO = "Pago"


class ReservaDeEstoque:
    """Usa os mesmos dados de pedidos do app.py (admin_data, lock e função de salvar)."""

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
        """Salva o pedido com o prazo da reserva, sem mexer no estoque do banco."""
        with self.lock:
            order["reserved_until"] = (
                datetime.now() + timedelta(minutes=self.minutos_reserva)
            ).isoformat(timespec="seconds")
            self.admin_data.setdefault("orders", []).insert(0, order)
            self.persist()
        return order

    def confirmar_pagamento_pedido(self, order_id):
        """Debita o estoque e marca o pedido como pago.

        Se o pedido já estiver pago (webhook repetido), não faz nada.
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
        """Cancela a reserva. O estoque do banco não muda porque nunca foi debitado."""
        with self.lock:
            order = self._buscar_pedido(order_id)
            if order is None:
                raise ValueError(f"Pedido {order_id} não encontrado.")
            if order.get("status") == STATUS_PAGO:
                return order  # pedido pago não pode ser cancelado aqui
            order["status"] = motivo
            order.pop("reserved_until", None)
            self.persist()
        return order

    def expirar_reservas_vencidas(self):
        """Cancela os pedidos pendentes que passaram do prazo da reserva."""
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
        """Estoque total menos o que está reservado em pedidos pendentes."""
        # Aproveita para expirar as reservas vencidas, assim não precisamos de um agendador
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
