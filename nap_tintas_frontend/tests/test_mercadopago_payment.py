"""Testes da criação da Order no Mercado Pago, contra um "Mercado Pago falso".

Rodar na pasta do projeto:   python -m unittest discover -s tests -v
Não precisa de internet nem de chave real.
"""
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from test_catalog import CUSTOMER, load_app  # reaproveita o mesmo jeito de subir o app.py


class FakeMercadoPago:
    """Imita só o endpoint POST /v1/orders da Orders API do Mercado Pago."""

    def __init__(self):
        self.requests = []
        self.falhar_com_status = None
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                if urlparse(self.path).path != "/v1/orders":
                    return self._send(404, {"message": "not found"})
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else {}
                outer.requests.append({
                    "body": body,
                    "authorization": self.headers.get("Authorization"),
                    "idempotency_key": self.headers.get("X-Idempotency-Key"),
                })
                if outer.falhar_com_status:
                    return self._send(outer.falhar_com_status, {"message": "erro simulado"})
                order_id = f"ORD-FAKE-{len(outer.requests)}"
                return self._send(201, {
                    "id": order_id,
                    "status": "created",
                    "total_amount": body.get("total_amount"),
                    "external_reference": body.get("external_reference"),
                    "checkout_url": f"{outer.url}/checkout/fake?order_id={order_id}",
                })

            def _send(self, code, payload):
                raw = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _produtos_json():
    produtos = [{"id": 1, "name": "Tinta A", "brand": "X", "category": "Parede", "price": 100, "stock": 12}]
    caminho = Path(tempfile.mkdtemp()) / "produtos.json"
    caminho.write_text(json.dumps(produtos), encoding="utf-8")
    return str(caminho)


class PagamentoComMercadoPagoTests(unittest.TestCase):
    def setUp(self):
        self.fake_mp = FakeMercadoPago()
        self.addCleanup(self.fake_mp.close)
        self.mod = load_app({
            "PRODUCTS_SOURCE": "json",
            "PRODUCTS_FILE": _produtos_json(),
            "MP_ACCESS_TOKEN": "TEST-token-de-mentira",
            "MP_WEBHOOK_SECRET": "segredo-de-mentira",
            "APP_BASE_URL": "http://localhost:5000",
            "MP_API_BASE_URL": self.fake_mp.url,
        })
        self.client = self.mod.app.test_client()

    def test_pedido_cria_order_de_verdade_e_devolve_checkout_url(self):
        r = self.client.post("/api/payment", json={"items": [{"id": 1, "quantity": 2}], "customer": CUSTOMER})
        self.assertEqual(r.status_code, 200, r.get_json())
        data = r.get_json()
        self.assertEqual(data["status"], "redirect")
        self.assertTrue(data["checkout_url"].startswith(self.fake_mp.url))
        self.assertEqual(len(self.fake_mp.requests), 1)
        enviado = self.fake_mp.requests[0]
        self.assertEqual(enviado["authorization"], "Bearer TEST-token-de-mentira")
        self.assertTrue(enviado["idempotency_key"])
        self.assertEqual(enviado["body"]["total_amount"], "200.00")
        self.assertEqual(enviado["body"]["external_reference"], data["order"]["id"])
        self.assertEqual(enviado["body"]["payer"]["email"], CUSTOMER["email"])

    def test_pedido_salva_o_id_da_order_e_muda_a_forma_de_pagamento(self):
        self.client.post("/api/payment", json={"items": [{"id": 1, "quantity": 1}], "customer": CUSTOMER})
        pedido = self.mod.ADMIN_DATA["orders"][0]
        self.assertEqual(pedido["payment"], "Mercado Pago")
        self.assertTrue(pedido["mp_order_id"].startswith("ORD-FAKE-"))

    def test_erro_do_mercado_pago_libera_a_reserva(self):
        self.fake_mp.falhar_com_status = 500
        r = self.client.post("/api/payment", json={"items": [{"id": 1, "quantity": 2}], "customer": CUSTOMER})
        self.assertEqual(r.status_code, 502)
        self.assertEqual(self.client.get("/api/products/1").get_json()["stock"], 12, "reserva foi liberada")

    def test_sem_mercado_pago_configurado_cai_no_modo_antigo(self):
        sem_mp = load_app({"PRODUCTS_SOURCE": "json", "PRODUCTS_FILE": _produtos_json()})
        cliente = sem_mp.app.test_client()
        r = cliente.post("/api/payment", json={"items": [{"id": 1, "quantity": 1}], "customer": CUSTOMER})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["status"], "pending")
        self.assertNotIn("checkout_url", r.get_json())


if __name__ == "__main__":
    unittest.main()

#Explicação didática: o FakeMercadoPago é igualzinho, em espírito, ao FakePostgREST que já existe para o Supabase — um servidor de mentira, rodando só durante o teste, que finge ser https://api.mercadopago.com. Os 4 testes cobrem: (1) o caminho feliz, conferindo que o pedido certo foi enviado; (2) que o id da order e a forma de pagamento ficam salvos no pedido; (3) que um erro do Mercado Pago libera a reserva de estoque; (4) que, sem Mercado Pago configurado, tudo volta a funcionar no modo antigo.