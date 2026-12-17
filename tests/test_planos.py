"""Planos Tokvia: tabela, conta da assinatura e GPU/hora.

Pagamento ainda não ativado: nenhum teste cobra nada; todos conferem
que a conta é simulação e que Enterprise não inventa preço.
"""

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import tokvia  # noqa: E402
from backend import planos  # noqa: E402


class TestPlanos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dados = planos.carregar()

    def test_tabela_fechada(self):
        precos = {p["slug"]: p["preco_mensal_usd"]
                  for p in self.dados["planos"]}
        self.assertEqual(precos, {"free": 0, "pro": 9, "team": 20,
                                  "enterprise": None})
        team = planos.buscar(self.dados, "team")
        self.assertTrue(team["por_pessoa"])

    def test_pagamento_nao_ativado_rotulado(self):
        self.assertFalse(self.dados["pagamento_ativado"])
        self.assertIn("não ativado", self.dados["aviso"])

    def test_conta_team_por_pessoa(self):
        conta = planos.calcular_assinatura(self.dados, "team", 5)
        self.assertEqual(conta["total_mensal_usd"], 100)
        self.assertFalse(conta["cobra_agora"])

    def test_conta_pro_e_free_nao_multiplicam(self):
        self.assertEqual(
            planos.calcular_assinatura(self.dados, "pro", 5)
            ["total_mensal_usd"], 9)
        self.assertEqual(
            planos.calcular_assinatura(self.dados, "free", 5)
            ["total_mensal_usd"], 0)

    def test_enterprise_sob_consulta_sem_preco_inventado(self):
        conta = planos.calcular_assinatura(self.dados, "enterprise", 50)
        self.assertIsNone(conta["total_mensal_usd"])
        self.assertIn("Sob consulta", conta["rotulo"])

    def test_plano_desconhecido_e_pessoas_invalidas(self):
        with self.assertRaises(ValueError):
            planos.buscar(self.dados, "gold")
        with self.assertRaises(ValueError):
            planos.calcular_assinatura(self.dados, "team", 0)

    def test_gpu_por_hora_referencia(self):
        self.assertEqual(self.dados["gpu_por_hora"]["a_partir_de_usd_hora"],
                         0.5)
        estimativa = planos.estimar_gpu(self.dados, 10)
        self.assertEqual(estimativa["estimativa_minima_usd"], 5.0)
        self.assertFalse(estimativa["cobra_agora"])
        self.assertIn("repasse", self.dados["gpu_por_hora"]["como_funciona"])
        self.assertIn("alugando GPU, sem comprar placa",
                      self.dados["gpu_por_hora"]["como_funciona"])

    def test_sem_cobranca_sobre_economia(self):
        # Receita: assinaturas + GPU alugada. Sem percentual da economia.
        self.assertNotIn("diferencial", self.dados)
        bruto = json.dumps(self.dados, ensure_ascii=False)
        self.assertNotIn("20% da economia", bruto)

    def test_cli_planos(self):
        saida = io.StringIO()
        with redirect_stdout(saida):
            codigo = tokvia.main(["planos", "--plano", "team",
                                  "--pessoas", "5", "--horas-gpu", "10"])
        texto = saida.getvalue()
        self.assertEqual(codigo, 0)
        for trecho in ("Free", "PRO", "Team", "Enterprise",
                       "US$ 20/pessoa/mês", "US$ 100.00/mês",
                       "US$ 0,50/hora", "assinaturas + GPU alugada",
                       "Pagamento ainda não ativado"):
            self.assertIn(trecho, texto)

    def test_json_valido_e_sem_nome_pessoal(self):
        bruto = (RAIZ / "dados" / "planos.json").read_text(encoding="utf-8")
        json.loads(bruto)
        self.assertNotIn("joaogabriel", bruto.lower())


if __name__ == "__main__":
    unittest.main()
