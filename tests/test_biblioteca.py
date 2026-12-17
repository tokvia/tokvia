"""Testes da biblioteca: catálogo, treinamento, Kaggle e Replicate.

Nenhum teste usa rede nem GPU: Replicate é testado com requisição falsa
e o script do Kaggle só na detecção/exportação de formato.
"""

import copy
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import catalogo, replicate, treinamento  # noqa: E402


class TestCatalogo(unittest.TestCase):
    def setUp(self):
        self.dados = catalogo.carregar()

    def test_catalogo_inicial_so_numero_real(self):
        medidos = [m for m in self.dados["modelos"] if m["status"] == "medido"]
        self.assertEqual(len(medidos), 1)
        self.assertEqual(medidos[0]["modelo"], "qwen2.5:0.5b")
        self.assertEqual(medidos[0]["tok_s_medido"], 20.68)
        self.assertEqual(medidos[0]["fonte_medicao"], "local")
        for m in self.dados["modelos"]:
            if m["status"] == "aguardando_medicao_gpu":
                self.assertIsNone(m["tok_s_medido"])
                self.assertIsNone(m["custo_1m_tokens_usd"])

    def test_custo_1m_so_com_medicao_e_custo(self):
        self.assertIsNone(catalogo.custo_por_1m_tokens(None, 2.5))
        self.assertIsNone(catalogo.custo_por_1m_tokens(100, None))
        # 100 tok/s, US$ 3,60/hora -> 360 mil tokens/hora -> US$ 10/1M
        self.assertEqual(catalogo.custo_por_1m_tokens(100, 3.6), 10.0)

    def test_importar_medicao_kaggle_atualiza_entrada(self):
        dados = copy.deepcopy(self.dados)
        entrada = catalogo.importar_resultado(dados, {
            "modelo": "llama3.1:8b", "slug": "llama-3.1-8b",
            "tok_s": 55.5, "latencia_media_s": 2.1, "fonte": "kaggle",
            "hardware": "Tesla T4", "custo_hora_usd": 0.35,
            "melhor_configuracao": {"concorrencia": 4, "motor": "Ollama"},
        })
        self.assertEqual(entrada["status"], "medido")
        self.assertEqual(entrada["fonte_medicao"], "kaggle")
        self.assertIsNotNone(entrada["custo_1m_tokens_usd"])
        self.assertEqual(len(dados["modelos"]), len(self.dados["modelos"]))

    def test_importar_sem_tok_s_recusa(self):
        with self.assertRaises(ValueError):
            catalogo.importar_resultado(copy.deepcopy(self.dados), {
                "modelo": "x", "fonte": "kaggle"})
        with self.assertRaises(ValueError):
            catalogo.importar_resultado(copy.deepcopy(self.dados), {
                "modelo": "x", "tok_s": 10, "fonte": "inventada"})

    def test_ranking_e_busca(self):
        dados = copy.deepcopy(self.dados)
        catalogo.importar_resultado(dados, {
            "modelo": "a", "tok_s": 100, "fonte": "kaggle",
            "custo_hora_usd": 3.6})
        catalogo.importar_resultado(dados, {
            "modelo": "b", "tok_s": 100, "fonte": "kaggle",
            "custo_hora_usd": 1.8})
        self.assertEqual([m["modelo"] for m in
                          catalogo.ranking_por_custo(dados)], ["b", "a"])
        self.assertEqual(len(catalogo.buscar(dados, status="medido")), 3)
        self.assertTrue(catalogo.buscar(dados, termo="mistral"))


class TestTreinamento(unittest.TestCase):
    def test_receitas_e_limites(self):
        dados = treinamento.carregar()
        metodos = {r["metodo"] for r in dados["receitas"]}
        self.assertEqual(metodos, {"lora", "qlora", "fine-tuning"})
        for r in dados["receitas"]:
            self.assertIn("sem_treino_ainda", r["status"])
        self.assertTrue(dados["limites_kaggle"])
        self.assertTrue(dados["conjuntos_dados"])

    def test_busca_e_comando_kaggle(self):
        dados = treinamento.carregar()
        qlora = treinamento.buscar_receitas(dados, metodo="qlora")
        self.assertEqual(len(qlora), 1)
        comando = treinamento.comando_kaggle(qlora[0])
        self.assertIn("tokvia_kaggle.py --treinar", comando)
        self.assertIn(qlora[0]["modelo_base"], comando)
        with self.assertRaises(ValueError):
            treinamento.buscar_receitas(dados, metodo="magica")


class TestReplicate(unittest.TestCase):
    def test_sem_chave_nao_executa(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            resultado = replicate.rodar("meta/meta-llama-3.1-8b-instruct", "oi")
        self.assertFalse(resultado["executado"])
        self.assertIn("REPLICATE_API_TOKEN", resultado["motivo"])

    def test_payload_valida_slug(self):
        payload = replicate.montar_payload(
            "meta/meta-llama-3.1-8b-instruct", "oi", 128)
        self.assertEqual(payload["input"]["max_tokens"], 128)
        with self.assertRaises(ValueError):
            replicate.montar_payload("sem-dono", "oi")

    def test_rodar_com_requisicao_falsa(self):
        respostas = [
            {"id": "abc", "status": "processing",
             "urls": {"get": "https://api.replicate.com/v1/predictions/abc"}},
            {"id": "abc", "status": "succeeded", "output": ["Olá", "!"]},
        ]
        chamadas = []

        def falsa(url, chave, payload=None, timeout=60.0):
            chamadas.append((url, payload))
            self.assertEqual(chave, "token-de-teste")
            return respostas.pop(0)

        with mock.patch.dict(os.environ,
                             {"REPLICATE_API_TOKEN": "token-de-teste"}):
            resultado = replicate.rodar(
                "meta/meta-llama-3.1-8b-instruct", "oi",
                _requisicao_fn=falsa, _dormir=lambda s: None)
        self.assertTrue(resultado["executado"])
        self.assertEqual(resultado["status"], "succeeded")
        self.assertEqual(resultado["saida"], "Olá!")
        self.assertNotIn("token-de-teste", json.dumps(resultado))


class TestKaggleScript(unittest.TestCase):
    def test_script_existe_e_detecta_gpu_sem_quebrar(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kaggle"))
        import tokvia_kaggle
        info = tokvia_kaggle.detectar_gpu()
        self.assertIn("gpu", info)  # pode ser None fora do Kaggle: honesto

    def test_treino_sem_pilha_erro_claro(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kaggle"))
        import tokvia_kaggle
        # Dataset inexistente ou pilha ausente: sempre RuntimeError claro,
        # nunca treino fingido.
        with self.assertRaises(RuntimeError):
            tokvia_kaggle.treinar_lora("modelo/x", "/nao/existe.jsonl",
                                       "saida", 1.0, 2e-4)


if __name__ == "__main__":
    unittest.main()
