"""Testes da Tokvia: lógica pura + integração com servidor HTTP local falso.

O servidor falso imita um endpoint compatível com OpenAI (com e sem streaming).
Isto NÃO é teste em GPU nem em modelo real — prova só que medir/comparar/
relatorio funcionam contra um endpoint HTTP de verdade.
"""

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tokvia  # noqa: E402


class TestLogicaPura(unittest.TestCase):
    def test_normalizar_url(self):
        self.assertEqual(tokvia.normalizar_url("http://localhost:8000"),
                         "http://localhost:8000/v1/chat/completions")
        self.assertEqual(tokvia.normalizar_url("http://localhost:11434/v1/"),
                         "http://localhost:11434/v1/chat/completions")
        self.assertEqual(
            tokvia.normalizar_url("http://x/v1/chat/completions"),
            "http://x/v1/chat/completions")

    def test_percentil_e_resumo(self):
        self.assertEqual(tokvia.percentil([1.0], 95), 1.0)
        self.assertAlmostEqual(tokvia.percentil([0.0, 10.0], 50), 5.0)
        resumo = tokvia.resumir_latencias([1.0, 2.0, 3.0])
        self.assertEqual(resumo["media_s"], 2.0)
        self.assertEqual(tokvia.resumir_latencias([])["media_s"], None)

    def test_estimativa_tokens_rotulada(self):
        self.assertEqual(tokvia.estimar_tokens_por_caracteres(""), 0)
        self.assertEqual(tokvia.estimar_tokens_por_caracteres("a" * 40), 10)

    def test_economia(self):
        # 100 tok/s -> 200 tok/s, US$ 2/hora, 36 milhões de tokens/mês:
        # antes 100h (US$200), depois 50h (US$100), economia US$100/mês.
        eco = tokvia.calcular_economia(100, 200, 2.0, 36_000_000)
        self.assertEqual(eco["custo_mes_antes_usd"], 200.0)
        self.assertEqual(eco["custo_mes_depois_usd"], 100.0)
        self.assertEqual(eco["economia_mes_usd"], 100.0)
        self.assertEqual(eco["economia_pct"], 50.0)
        with self.assertRaises(ValueError):
            tokvia.calcular_economia(0, 200, 2.0, 1000)

    def test_cobranca_20_por_cento_da_economia(self):
        eco = tokvia.calcular_economia(100, 200, 2.0, 36_000_000)
        self.assertEqual(eco["taxa_cobranca"], 0.20)
        self.assertEqual(eco["cobranca_tokvia_mes_usd"], 20.0)
        self.assertEqual(eco["cobranca_tokvia_ano_usd"], 240.0)
        self.assertEqual(eco["economia_liquida_mes_usd"], 80.0)
        self.assertEqual(eco["economia_liquida_ano_usd"], 960.0)

    def test_sem_economia_sem_cobranca(self):
        eco = tokvia.calcular_economia(200, 100, 2.0, 36_000_000)
        self.assertLess(eco["economia_mes_usd"], 0)
        self.assertEqual(eco["cobranca_tokvia_mes_usd"], 0.0)
        eco_zero = tokvia.calcular_economia(100, 100, 2.0, 36_000_000)
        self.assertEqual(eco_zero["cobranca_tokvia_mes_usd"], 0.0)

    def test_taxa_configuravel(self):
        eco = tokvia.calcular_economia(100, 200, 2.0, 36_000_000, taxa_cobranca=0.10)
        self.assertEqual(eco["cobranca_tokvia_mes_usd"], 10.0)
        self.assertEqual(eco["economia_liquida_mes_usd"], 90.0)
        with self.assertRaises(ValueError):
            tokvia.calcular_economia(100, 200, 2.0, 1000, taxa_cobranca=1.5)

    def test_economia_negativa_quando_piora(self):
        eco = tokvia.calcular_economia(200, 100, 2.0, 36_000_000)
        self.assertLess(eco["economia_mes_usd"], 0)

    def test_escolher_melhor(self):
        resultados = [
            {"ok": 4, "tok_s_total": 100, "latencia": {"media_s": 1.0}},
            {"ok": 4, "tok_s_total": 300, "latencia": {"media_s": 2.0}},
            {"ok": 0, "tok_s_total": None, "latencia": {"media_s": 0.1}},
        ]
        self.assertEqual(tokvia.escolher_melhor(resultados, "custo")["tok_s_total"], 300)
        self.assertEqual(
            tokvia.escolher_melhor(resultados, "velocidade")["latencia"]["media_s"], 1.0)
        self.assertIsNone(tokvia.escolher_melhor([], "custo"))


class _EndpointFalso(BaseHTTPRequestHandler):
    """Imita /v1/chat/completions com usage e streaming SSE."""

    def do_POST(self):  # noqa: N802
        tamanho = int(self.headers.get("Content-Length", 0))
        corpo = json.loads(self.rfile.read(tamanho) or b"{}")
        if corpo.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for pedaco in ("Olá", " mundo"):
                evento = {"choices": [{"delta": {"content": pedaco}}]}
                self.wfile.write(f"data: {json.dumps(evento)}\n\n".encode())
            final = {"choices": [], "usage": {"completion_tokens": 20}}
            self.wfile.write(f"data: {json.dumps(final)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            resposta = {
                "choices": [{"message": {"content": "resposta de teste"}}],
                "usage": {"completion_tokens": 20, "prompt_tokens": 5},
            }
            dados = json.dumps(resposta).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

    def log_message(self, *a):
        pass


class TestIntegracao(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.servidor = ThreadingHTTPServer(("127.0.0.1", 0), _EndpointFalso)
        cls.porta = cls.servidor.server_address[1]
        cls.thread = threading.Thread(target=cls.servidor.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.porta}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.servidor.shutdown()

    def test_medir_sem_stream(self):
        m = tokvia.medir(self.url, "modelo-teste", None, requests=4,
                         concurrency=2, max_tokens=32, prompt="oi")
        self.assertEqual(m["ok"], 4)
        self.assertEqual(m["falhas"], 0)
        self.assertEqual(m["tokens_saida_total"], 80)  # 4 x 20 do usage
        self.assertEqual(m["fonte_tokens"], "usage da resposta")
        self.assertGreater(m["tok_s_total"], 0)
        self.assertIsNone(m["ttft_medio_s"])

    def test_medir_com_stream_ttft(self):
        m = tokvia.medir(self.url, "modelo-teste", None, requests=2,
                         concurrency=1, max_tokens=32, prompt="oi", stream=True)
        self.assertEqual(m["ok"], 2)
        self.assertIsNotNone(m["ttft_medio_s"])
        self.assertEqual(m["tokens_saida_total"], 40)

    def test_comparar_e_recomendar(self):
        resultados = []
        for conc in (1, 4):
            m = tokvia.medir(self.url, "modelo-teste", None, requests=4,
                             concurrency=conc, max_tokens=32, prompt="oi")
            m["concorrencia_testada"] = conc
            resultados.append(m)
        melhor = tokvia.escolher_melhor(resultados, "custo")
        self.assertIsNotNone(melhor)
        self.assertIn(melhor["concorrencia_testada"], (1, 4))

    def test_endpoint_fora_do_ar_erro_claro(self):
        with self.assertRaises(tokvia.ErroEndpoint):
            tokvia.medir("http://127.0.0.1:9/v1", "x", None, requests=1,
                         concurrency=1, max_tokens=8, prompt="oi", timeout=2)

    def test_salvar_e_carregar(self):
        import tempfile, os
        m = tokvia.medir(self.url, "modelo-teste", None, requests=1,
                         concurrency=1, max_tokens=32, prompt="oi")
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, "medicoes.json")
            tokvia.salvar_medicao(m, caminho)
            tokvia.salvar_medicao(m, caminho)
            ultima = tokvia.carregar_ultima_medicao(caminho)
            self.assertEqual(ultima["model"], "modelo-teste")
            historico = json.loads(Path(caminho).read_text())
            self.assertEqual(len(historico), 2)

    def test_painel_vazio_honesto(self):
        pagina = tokvia._pagina_painel("/tmp/nao-existe-tokvia.json")
        self.assertIn("Nenhuma medição salva ainda", pagina)
        self.assertIn("Tokvia", pagina)


if __name__ == "__main__":
    unittest.main()
