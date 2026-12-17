"""Para quem é: os 6 públicos, plano indicado e gancho.

Pagamento ainda não ativado: o mapa só indica o plano, não cobra.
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
from backend import planos, publico  # noqa: E402


class TestPublico(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dados = publico.carregar()

    def test_seis_publicos_na_ordem(self):
        nomes = [p["nome"] for p in self.dados["publicos"]]
        self.assertEqual(nomes, ["Desenvolvedores", "Startups", "Empresas",
                                 "Enterprise", "Laboratórios",
                                 "Universidades"])

    def test_plano_indicado_existe_na_tabela(self):
        tabela = planos.carregar()
        for item in self.dados["publicos"]:
            self.assertEqual(planos.buscar(tabela, item["plano"])["slug"],
                             item["plano"])
            self.assertTrue(item["gancho"])
            self.assertTrue(item["plano_rotulo"])

    def test_estrategia_e_aviso(self):
        self.assertIn("Grátis atrai desenvolvedor e universidade",
                      self.dados["estrategia"])
        self.assertIn("não ativado", self.dados["aviso"])

    def test_buscar_e_desconhecido(self):
        self.assertEqual(publico.buscar(self.dados, "startups")["plano"],
                         "pro")
        with self.assertRaises(ValueError):
            publico.buscar(self.dados, "governo")

    def test_cli_publico(self):
        saida = io.StringIO()
        with redirect_stdout(saida):
            codigo = tokvia.main(["publico"])
        texto = saida.getvalue()
        self.assertEqual(codigo, 0)
        for trecho in ("Desenvolvedores", "Startups", "Empresas",
                       "Enterprise", "Laboratórios", "Universidades",
                       "Free — US$ 0", "Team — US$ 20/pessoa/mês",
                       "Pagamento ainda não ativado"):
            self.assertIn(trecho, texto)

    def test_paginas_tem_secao_para_quem_e(self):
        for caminho in ("frontend/index.html", "docs/index.html"):
            texto = (RAIZ / caminho).read_text(encoding="utf-8")
            self.assertIn("Para quem é", texto, caminho)
        pagina = (RAIZ / "docs" / "index.html").read_text(encoding="utf-8")
        for nome in ("DESENVOLVEDORES", "STARTUPS", "EMPRESAS",
                     "ENTERPRISE", "LABORATÓRIOS", "UNIVERSIDADES"):
            self.assertIn(nome, pagina)

    def test_json_valido_e_sem_nome_pessoal(self):
        bruto = (RAIZ / "dados" / "publico.json").read_text(encoding="utf-8")
        json.loads(bruto)
        self.assertNotIn("joaogabriel", bruto.lower())


if __name__ == "__main__":
    unittest.main()
