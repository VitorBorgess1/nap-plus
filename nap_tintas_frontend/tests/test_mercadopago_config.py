"""Testes da configuração do Mercado Pago (sem rede, sem chave real).

Rodar na pasta do projeto:   python -m unittest discover -s tests -v
"""
import importlib
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_ENV_KEYS = ("MP_ACCESS_TOKEN", "MP_WEBHOOK_SECRET", "APP_BASE_URL")


def load_mp_config(env):
    """Importa mercadopago_config.py do zero, só com as variáveis dadas."""
    for k in _ENV_KEYS:
        os.environ.pop(k, None)
    os.environ.update(env)
    sys.modules.pop("mercadopago_config", None)
    return importlib.import_module("mercadopago_config")


class MercadoPagoConfigTests(unittest.TestCase):
    def test_sem_nenhuma_variavel_fica_nao_configurado(self):
        cfg = load_mp_config({})
        self.assertFalse(cfg.MP_CONFIGURED)
        self.assertEqual(cfg.notification_url(), "")
        self.assertEqual(cfg.return_url(), "")

    def test_com_tudo_definido_fica_configurado(self):
        cfg = load_mp_config({
            "MP_ACCESS_TOKEN": "TEST-1234",
            "MP_WEBHOOK_SECRET": "segredo",
            "APP_BASE_URL": "https://abcd-1234.ngrok-free.app",
        })
        self.assertTrue(cfg.MP_CONFIGURED)
        self.assertTrue(cfg.MP_IS_TEST_TOKEN)
        self.assertEqual(cfg.notification_url(), "https://abcd-1234.ngrok-free.app/api/payments/webhook")
        self.assertEqual(cfg.return_url(), "https://abcd-1234.ngrok-free.app/pagamento/retorno")

    def test_token_de_producao_nao_e_marcado_como_teste(self):
        cfg = load_mp_config({
            "MP_ACCESS_TOKEN": "APP_USR-1234",
            "MP_WEBHOOK_SECRET": "segredo",
            "APP_BASE_URL": "https://loja.com",
        })
        self.assertFalse(cfg.MP_IS_TEST_TOKEN)

    def test_barra_final_na_url_e_removida(self):
        cfg = load_mp_config({
            "MP_ACCESS_TOKEN": "TEST-1234",
            "MP_WEBHOOK_SECRET": "segredo",
            "APP_BASE_URL": "https://abcd-1234.ngrok-free.app/",
        })
        self.assertEqual(cfg.APP_BASE_URL, "https://abcd-1234.ngrok-free.app")


if __name__ == "__main__":
    unittest.main()


# Explicação didática: cada teste simula uma "foto" diferente do .env (sem nada, com tudo certo, com token de produção, com barra sobrando na URL) e verifica se mercadopago_config.py reage do jeito certo. Isso segue exatamente o mesmo estilo dos testes que já existem no projeto (unittest, sem precisar de internet).