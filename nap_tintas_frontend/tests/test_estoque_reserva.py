"""Testes da camada de reserva de estoque (sem Flask, sem rede, sem Supabase).

Rodar na pasta do projeto:   python -m unittest discover -s tests -v
"""
import sys
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estoque_reserva import ReservaDeEstoque, STATUS_PAGO


class FakeCatalog:
    """Catálogo falso em memória: só o suficiente para testar esta camada sozinha."""

    def __init__(self, produtos):
        self.produtos = {p["id"]: dict(p) for p in produtos}

    def get(self, product_id, fresh=False):
        produto = self.produtos.get(product_id)
        return dict(produto) if produto else None

    def update(self, product_id, dados):
        self.produtos[product_id].update(dados)
        return self.produtos[product_id]


def make_order(order_id, lines, status="Aguardando pagamento"):
    return {"id": order_id, "status": status, "lines": lines}


class ReservaDeEstoqueTests(unittest.TestCase):
    def setUp(self):
        self.admin_data = {"orders": []}
        self.lock = threading.RLock()
        self.persist_chamadas = []
        self.catalog = FakeCatalog([{"id": 1, "stock": 10}])
        self.estoque = ReservaDeEstoque(
            self.admin_data, self.lock, lambda: self.persist_chamadas.append(1), self.catalog
        )

    def test_reservar_nao_debita_estoque_no_banco(self):
        pedido = make_order("PED-1", [{"id": 1, "name": "Tinta", "quantity": 3}])
        self.estoque.reservar_estoque_pedido(pedido)
        self.assertEqual(self.catalog.get(1)["stock"], 10)
        self.assertIn("reserved_until", pedido)
        self.assertEqual(self.admin_data["orders"][0]["id"], "PED-1")

    def test_disponivel_desconta_pedidos_pendentes(self):
        self.estoque.reservar_estoque_pedido(make_order("PED-1", [{"id": 1, "name": "Tinta", "quantity": 3}]))
        self.estoque.reservar_estoque_pedido(make_order("PED-2", [{"id": 1, "name": "Tinta", "quantity": 2}]))
        self.assertEqual(self.estoque.estoque_disponivel(1, estoque_total=10), 5)

    def test_confirmar_debita_estoque_e_marca_pago(self):
        pedido = make_order("PED-1", [{"id": 1, "name": "Tinta", "quantity": 3}])
        self.estoque.reservar_estoque_pedido(pedido)
        self.estoque.confirmar_pagamento_pedido("PED-1")
        self.assertEqual(self.catalog.get(1)["stock"], 7)
        self.assertEqual(pedido["status"], STATUS_PAGO)
        self.assertNotIn("reserved_until", pedido)

    def test_confirmar_duas_vezes_nao_debita_duas_vezes(self):
        pedido = make_order("PED-1", [{"id": 1, "name": "Tinta", "quantity": 3}])
        self.estoque.reservar_estoque_pedido(pedido)
        self.estoque.confirmar_pagamento_pedido("PED-1")
        self.estoque.confirmar_pagamento_pedido("PED-1")  # webhook duplicado
        self.assertEqual(self.catalog.get(1)["stock"], 7)  # não caiu para 4

    def test_liberar_nao_mexe_no_estoque_e_libera_disponibilidade(self):
        pedido = make_order("PED-1", [{"id": 1, "name": "Tinta", "quantity": 3}])
        self.estoque.reservar_estoque_pedido(pedido)
        self.estoque.liberar_reserva_pedido("PED-1", motivo="Cancelado")
        self.assertEqual(self.catalog.get(1)["stock"], 10)
        self.assertEqual(pedido["status"], "Cancelado")
        self.assertEqual(self.estoque.estoque_disponivel(1, estoque_total=10), 10)

    def test_liberar_nao_cancela_pedido_ja_pago(self):
        pedido = make_order("PED-1", [{"id": 1, "name": "Tinta", "quantity": 3}])
        self.estoque.reservar_estoque_pedido(pedido)
        self.estoque.confirmar_pagamento_pedido("PED-1")
        self.estoque.liberar_reserva_pedido("PED-1", motivo="Cancelado")
        self.assertEqual(pedido["status"], STATUS_PAGO)

    def test_reserva_expirada_libera_estoque_automaticamente(self):
        pedido = make_order("PED-1", [{"id": 1, "name": "Tinta", "quantity": 3}])
        self.estoque.reservar_estoque_pedido(pedido)
        pedido["reserved_until"] = (datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")
        self.assertEqual(self.estoque.estoque_disponivel(1, estoque_total=10), 10)
        self.assertEqual(pedido["status"], "Cancelado (expirado)")

    def test_pedido_inexistente_gera_erro_claro(self):
        with self.assertRaises(ValueError):
            self.estoque.confirmar_pagamento_pedido("PED-999")


if __name__ == "__main__":
    unittest.main()