"""Testes da v0.3.0: demo, instalar, aplicar e guarda de qualidade.

A demo usa o servidor de teste local da própria Tokvia (não é modelo de
IA real). Os testes provam o fluxo de 1 comando, a geração do aplicar.sh
sem executar, e a checagem simples de qualidade.
"""

import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tokvia  # noqa: E402


class TestDemo(unittest.TestCase):
    def test_demo_um_comando_funciona_e_rotula(self):
        saida = io.StringIO()
        with redirect_stdout(saida):
            resultado = tokvia.executar_demo(requests=4)
        texto = saida.getvalue()
        self.assertIn("NÃO é um modelo de IA real", texto)
        self.assertIn("servidor de teste", texto)
        self.assertIn("Demo OK", texto)
        self.assertEqual(resultado["medicao"]["ok"], 4)
        self.assertEqual(resultado["medicao"]["falhas"], 0)
        self.assertGreater(resultado["medicao"]["tok_s_total"], 0)
        self.assertEqual(len(resultado["resultados"]), 3)
        self.assertIsNotNone(resultado["melhor"])
        self.assertFalse(resultado["qualidade"]["alerta"])

    def test_servidor_teste_responde_perguntas_fixas(self):
        servidor, url = tokvia.iniciar_servidor_teste(0)
        try:
            respostas = tokvia.coletar_respostas(url, "tokvia-teste", None)
        finally:
            servidor.shutdown()
            servidor.server_close()
        self.assertEqual(len(respostas), len(tokvia.PERGUNTAS_QUALIDADE))
        self.assertIn("Brasília", respostas[0]["resposta"])
        self.assertEqual(respostas[2]["resposta"], "42")


class TestInstalar(unittest.TestCase):
    def test_verificar_sem_testes_ok(self):
        with tempfile.TemporaryDirectory() as pasta:
            resultado = tokvia.verificar_instalacao(
                pasta_dados=os.path.join(pasta, "dados"),
                executar_testes=False)
        self.assertTrue(resultado["ok"], resultado["verificacoes"])
        nomes = [v["nome"] for v in resultado["verificacoes"]]
        self.assertTrue(any("Python" in n for n in nomes))
        self.assertTrue(any("Pasta de dados" in n for n in nomes))

    def test_instalar_sh_existe_e_e_executavel(self):
        script = Path(__file__).resolve().parent.parent / "instalar.sh"
        self.assertTrue(script.exists())
        self.assertTrue(os.access(script, os.X_OK))
        self.assertIn("tokvia.py instalar", script.read_text(encoding="utf-8"))


class TestAplicar(unittest.TestCase):
    def test_gera_script_vllm_e_ollama(self):
        script = tokvia.gerar_script_aplicar(
            model="llama3.1", concorrencia=8, max_model_len=8192,
            gpu_memory_utilization=0.90)
        self.assertIn("--max-num-seqs 8", script)
        self.assertIn("--max-model-len 8192", script)
        self.assertIn("--gpu-memory-utilization 0.9", script)
        self.assertIn("OLLAMA_NUM_PARALLEL=8", script)
        self.assertIn("ollama pull llama3.1", script)
        self.assertIn("não executa isto sozinha", script)

    def test_salvar_script_executavel_sem_executar(self):
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, "aplicar.sh")
            conteudo = tokvia.salvar_script_aplicar(
                caminho, model="modelo-x", concorrencia=4, motor="vllm")
            self.assertTrue(Path(caminho).exists())
            self.assertEqual(Path(caminho).read_text(encoding="utf-8"), conteudo)
            modo = Path(caminho).stat().st_mode
            self.assertTrue(modo & stat.S_IXUSR)
            self.assertNotIn("ollama serve", conteudo)

    def test_validacao_de_parametros(self):
        with self.assertRaises(ValueError):
            tokvia.gerar_script_aplicar(model="x", concorrencia=0)
        with self.assertRaises(ValueError):
            tokvia.gerar_script_aplicar(
                model="x", concorrencia=1, gpu_memory_utilization=1.5)
        with self.assertRaises(ValueError):
            tokvia.gerar_script_aplicar(model="x", concorrencia=1, motor="foo")

    def test_executar_exige_confirmacao_aplicar(self):
        chamadas = []

        def runner_falso(cmd, check=False):
            chamadas.append(cmd)

        self.assertFalse(tokvia.confirmar_e_executar(
            "aplicar.sh", "vllm", "sim", runner=runner_falso))
        self.assertEqual(chamadas, [])
        self.assertTrue(tokvia.confirmar_e_executar(
            "aplicar.sh", "vllm", "APLICAR", runner=runner_falso))
        self.assertEqual(chamadas, [["bash", "aplicar.sh", "vllm"]])

    def test_config_a_partir_de_medicoes_salvas(self):
        medicoes = [
            {"model": "m1", "ok": 4, "tok_s_total": 100,
             "config": {"concurrency": 1}, "latencia": {"media_s": 1.0}},
            {"model": "m1", "ok": 8, "tok_s_total": 300,
             "config": {"concurrency": 4}, "latencia": {"media_s": 2.0}},
        ]
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, "medicoes.json")
            Path(caminho).write_text(json.dumps(medicoes), encoding="utf-8")
            melhor = tokvia._config_da_medicao(caminho, "custo")
        self.assertEqual(melhor["concorrencia_testada"], 4)


class TestQualidade(unittest.TestCase):
    def test_similaridade(self):
        self.assertEqual(tokvia.similaridade_texto("Brasília", "brasilia"), 1.0)
        self.assertEqual(tokvia.similaridade_texto("", ""), 1.0)
        self.assertEqual(tokvia.similaridade_texto("resposta", ""), 0.0)
        self.assertGreater(
            tokvia.similaridade_texto("a capital é Brasília",
                                      "a capital do Brasil é Brasília"), 0.5)
        self.assertLess(
            tokvia.similaridade_texto("vermelho azul amarelo",
                                      "banana maçã uva pera"), 0.3)

    def test_sem_degradacao_sem_alerta(self):
        antes = [{"pergunta": "p1", "resposta": "A capital é Brasília."}]
        resultado = tokvia.comparar_qualidade(antes, antes)
        self.assertEqual(resultado["similaridade_media"], 1.0)
        self.assertFalse(resultado["alerta"])
        self.assertIn("checagem simples", resultado["rotulo"])

    def test_degradacao_alem_da_tolerancia_alerta(self):
        antes = [{"pergunta": "p1", "resposta": "A capital do Brasil é Brasília."},
                 {"pergunta": "p2", "resposta": "Vermelho, azul e amarelo."}]
        depois = [{"pergunta": "p1", "resposta": "Não sei responder isso."},
                  {"pergunta": "p2", "resposta": "Banana, maçã e uva."}]
        resultado = tokvia.comparar_qualidade(antes, depois, tolerancia=0.20)
        self.assertTrue(resultado["alerta"])
        self.assertGreater(resultado["degradacao"], 0.20)
        # Com tolerância folgada, o mesmo caso não alerta.
        folgado = tokvia.comparar_qualidade(antes, depois, tolerancia=0.99)
        self.assertFalse(folgado["alerta"])

    def test_cli_qualidade_com_json(self):
        antes = [{"pergunta": "p1", "resposta": "42"}]
        depois = [{"pergunta": "p1", "resposta": "42"}]
        with tempfile.TemporaryDirectory() as pasta:
            a = os.path.join(pasta, "antes.json")
            d = os.path.join(pasta, "depois.json")
            Path(a).write_text(json.dumps(antes), encoding="utf-8")
            Path(d).write_text(json.dumps(depois), encoding="utf-8")
            saida = io.StringIO()
            with redirect_stdout(saida):
                codigo = tokvia.main(["qualidade", "--antes-json", a,
                                      "--depois-json", d])
        self.assertEqual(codigo, 0)
        self.assertIn("OK:", saida.getvalue())


class TestVersao(unittest.TestCase):
    def test_versao_atual(self):
        self.assertEqual(tokvia.VERSAO, "0.5.0")


if __name__ == "__main__":
    unittest.main()
