"""Testes de pagamentos: fatura dos 20%, provedores e simulação.

Nenhum teste envia cobrança real: sem chave no ambiente, tudo é
simulação; o envio com chave é testado com urlopen substituído.
"""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tokvia
from backend import pagamentos


class TestFatura(unittest.TestCase):
    def test_20_por_cento_da_economia(self):
        f = pagamentos.gerar_fatura(3000, provedor="asaas", metodo="pix")
        self.assertEqual(f["cobranca_usd"], 600.0)
        self.assertEqual(f["economia_liquida_cliente_usd"], 2400.0)
        self.assertFalse(f["nada_a_cobrar"])

    def test_mesma_conta_do_relatorio(self):
        # A fatura usa tokvia.calcular_cobranca, a mesma do relatório.
        eco = tokvia.calcular_economia(100, 200, 2.0, 36_000_000)
        f = pagamentos.gerar_fatura(eco["economia_mes_usd"])
        self.assertEqual(f["cobranca_usd"], eco["cobranca_tokvia_mes_usd"])

    def test_sem_economia_sem_cobranca(self):
        for economia in (0, -500):
            f = pagamentos.gerar_fatura(economia)
            self.assertEqual(f["cobranca_usd"], 0.0)
            self.assertTrue(f["nada_a_cobrar"])
            resultado = pagamentos.enviar_fatura(f, "COBRAR")
            self.assertFalse(resultado["enviado"])

    def test_cambio_converte_para_real(self):
        f = pagamentos.gerar_fatura(3000, cambio=5.40)
        self.assertEqual(f["moeda"], "BRL")
        self.assertEqual(f["valor"], 3240.0)
        self.assertFalse(f["conversao_pendente"])

    def test_sem_cambio_avisa_conversao_pendente(self):
        f = pagamentos.gerar_fatura(3000, provedor="asaas", metodo="pix")
        self.assertTrue(f["conversao_pendente"])
        with mock.patch.dict(os.environ, {"ASAAS_API_KEY": "chave-teste"}):
            resultado = pagamentos.enviar_fatura(f, "COBRAR")
        self.assertFalse(resultado["enviado"])
        self.assertTrue(resultado["simulacao"])

    def test_metodo_invalido_para_provedor(self):
        with self.assertRaises(ValueError):
            pagamentos.gerar_fatura(3000, provedor="stripe", metodo="pix")
        with self.assertRaises(ValueError):
            pagamentos.gerar_fatura(3000, provedor="asaas", metodo="transferencia")
        with self.assertRaises(ValueError):
            pagamentos.gerar_fatura(3000, provedor="desconhecido")


class TestProvedores(unittest.TestCase):
    def test_payload_asaas_pix(self):
        f = pagamentos.gerar_fatura(3000, provedor="asaas", metodo="pix",
                                    cambio=5.0, cliente="cus_123")
        req = pagamentos.montar_requisicao(f)
        self.assertEqual(req["url"], "https://api.asaas.com/v3/payments")
        self.assertEqual(req["payload"]["billingType"], "PIX")
        self.assertEqual(req["payload"]["value"], 3000.0)
        self.assertEqual(req["payload"]["customer"], "cus_123")

    def test_payload_mercado_pago_boleto(self):
        f = pagamentos.gerar_fatura(1000, provedor="mercado-pago",
                                    metodo="boleto", cambio=5.0)
        req = pagamentos.montar_requisicao(f)
        self.assertEqual(req["payload"]["payment_method_id"], "bolbradesco")
        self.assertEqual(req["payload"]["transaction_amount"], 1000.0)

    def test_payload_stripe_cartao_em_centavos(self):
        f = pagamentos.gerar_fatura(3000, provedor="stripe", metodo="cartao")
        req = pagamentos.montar_requisicao(f)
        self.assertEqual(req["payload"]["payment_method_types[]"], "card")
        self.assertEqual(
            req["payload"]["line_items[0][price_data][unit_amount]"], "60000")
        self.assertEqual(
            req["payload"]["line_items[0][price_data][currency]"], "usd")

    def test_requisicao_nunca_exibe_chave(self):
        with mock.patch.dict(os.environ, {"ASAAS_API_KEY": "segredo-123"}):
            f = pagamentos.gerar_fatura(3000, cambio=5.0)
            texto = json.dumps(pagamentos.montar_requisicao(f))
        self.assertNotIn("segredo-123", texto)
        self.assertIn("ASAAS_API_KEY", texto)


class TestSimulacaoEEnvio(unittest.TestCase):
    def test_sem_chave_e_simulacao(self):
        f = pagamentos.gerar_fatura(3000, cambio=5.0)
        with mock.patch.dict(os.environ, {}, clear=True):
            resultado = pagamentos.enviar_fatura(f, "COBRAR")
        self.assertFalse(resultado["enviado"])
        self.assertTrue(resultado["simulacao"])

    def test_sem_confirmacao_nao_envia(self):
        f = pagamentos.gerar_fatura(3000, cambio=5.0)
        with mock.patch.dict(os.environ, {"ASAAS_API_KEY": "chave-teste"}):
            resultado = pagamentos.enviar_fatura(f, "sim")
        self.assertFalse(resultado["enviado"])
        self.assertTrue(resultado["simulacao"])

    def test_envio_com_chave_e_confirmacao(self):
        f = pagamentos.gerar_fatura(3000, cambio=5.0)
        resposta = mock.MagicMock()
        resposta.status = 200
        resposta.read.return_value = json.dumps(
            {"id": "pay_1", "invoiceUrl": "https://exemplo.com/fatura"}).encode()
        resposta.__enter__ = mock.Mock(return_value=resposta)
        resposta.__exit__ = mock.Mock(return_value=False)
        with mock.patch.dict(os.environ, {"ASAAS_API_KEY": "chave-teste"}), \
                mock.patch("backend.pagamentos.urllib.request.urlopen",
                           return_value=resposta) as urlopen:
            resultado = pagamentos.enviar_fatura(f, "COBRAR")
        self.assertTrue(resultado["enviado"])
        self.assertEqual(resultado["url_pagamento"], "https://exemplo.com/fatura")
        pedido = urlopen.call_args[0][0]
        self.assertEqual(pedido.headers.get("Access_token"), "chave-teste")


class TestCliFatura(unittest.TestCase):
    def _rodar(self, argv):
        saida = io.StringIO()
        with redirect_stdout(saida):
            codigo = tokvia.main(argv)
        return codigo, saida.getvalue()

    def test_cli_simulacao(self):
        codigo, texto = self._rodar(
            ["fatura", "--economia-mensal", "3000",
             "--provedor", "asaas", "--metodo", "pix"])
        self.assertEqual(codigo, 0)
        self.assertIn("US$ 600.00", texto)
        self.assertIn("US$ 2400.00", texto)
        self.assertIn("SIMULAÇÃO", texto)

    def test_cli_sem_economia(self):
        codigo, texto = self._rodar(
            ["fatura", "--economia-mensal", "0",
             "--provedor", "stripe", "--metodo", "cartao"])
        self.assertEqual(codigo, 0)
        self.assertIn("Sem economia, sem cobrança", texto)

    def test_cli_enviar_sem_chave_continua_simulacao(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            codigo, texto = self._rodar(
                ["fatura", "--economia-mensal", "3000", "--enviar"])
        self.assertEqual(codigo, 0)
        self.assertIn("SIMULAÇÃO", texto)
        self.assertIn("Nada foi enviado", texto)


if __name__ == "__main__":
    unittest.main()
