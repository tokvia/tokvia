"""Testes do servidor Tokvia, do banco SQLite e do agente.

Usa um endpoint falso local (imita OpenAI) e porta efêmera.
NÃO é teste em GPU nem modelo real.
"""

import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent  # noqa: E402
import server  # noqa: E402
import tokvia  # noqa: E402
from backend import db  # noqa: E402


class EndpointFalso(BaseHTTPRequestHandler):
    """Imita POST /v1/chat/completions com usage."""

    def do_POST(self):  # noqa: N802
        tamanho = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(tamanho)
        corpo = json.dumps({
            "choices": [{"message": {"content": "Resposta de teste."}}],
            "usage": {"completion_tokens": 20, "prompt_tokens": 10,
                      "total_tokens": 30},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def log_message(self, *args):
        pass


def subir(servidor):
    fio = threading.Thread(target=servidor.serve_forever, daemon=True)
    fio.start()
    return fio


def pedir(url, dados=None):
    if dados is None:
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")
    req = urllib.request.Request(
        url, data=json.dumps(dados).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


class BaseComServidores(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.endpoint = ThreadingHTTPServer(("127.0.0.1", 0), EndpointFalso)
        subir(cls.endpoint)
        cls.url_endpoint = f"http://127.0.0.1:{cls.endpoint.server_address[1]}/v1"
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = str(Path(cls.tmp.name) / "tokvia.db")
        cls.app = server.criar_servidor("127.0.0.1", 0, cls.db_path)
        subir(cls.app)
        cls.base = f"http://127.0.0.1:{cls.app.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.app.shutdown()
        cls.endpoint.shutdown()
        cls.tmp.cleanup()


class TestBanco(unittest.TestCase):
    def test_salvar_listar_obter(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = str(Path(tmp) / "t.db")
            medicao = {
                "quando": "2026-12-17T00:00:00+00:00", "url": "http://x/v1",
                "model": "m", "config": {"concurrency": 4, "max_tokens": 128,
                                         "requests": 8},
                "ok": 8, "falhas": 0, "tempo_total_s": 2.0,
                "latencia": {"media_s": 1.0, "p50_s": 1.0, "p95_s": 1.2},
                "ttft_medio_s": None, "tokens_saida_total": 160,
                "tok_s_total": 80.0, "fonte_tokens": "usage da resposta",
            }
            mid = db.salvar_medicao(caminho, medicao, origem="medir")
            self.assertGreater(mid, 0)
            lista = db.listar_medicoes(caminho)
            self.assertEqual(len(lista), 1)
            self.assertEqual(lista[0]["tok_s_total"], 80.0)
            self.assertEqual(db.obter_medicao(caminho, mid)["model"], "m")
            self.assertIsNone(db.obter_medicao(caminho, 9999))

    def test_aplicacoes(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = str(Path(tmp) / "t.db")
            aid = db.salvar_aplicacao(caminho, {
                "url": "http://x/v1", "model": "m", "objetivo": "custo",
                "config_escolhida": {"concurrency": 8},
                "antes": {"tok_s_total": 50}, "depois": {"tok_s_total": 100},
                "economia": {"economia_mes_usd": 10},
            })
            self.assertGreater(aid, 0)
            historico = db.listar_aplicacoes(caminho)
            self.assertEqual(historico[0]["config_escolhida"]["concurrency"], 8)


class TestAgente(BaseComServidores):
    def test_agente_escolhe_e_registra(self):
        aplicacao = agent.aplicar_melhor_configuracao(
            url=self.url_endpoint, model="modelo-teste", objetivo="custo",
            concorrencias=[1, 4], requests_por_config=4, max_tokens=16,
            custo_hora_usd=2.0, tokens_mes=36_000_000, db_path=self.db_path,
        )
        self.assertEqual(len(aplicacao["resultados"]), 2)
        self.assertIn(aplicacao["config_escolhida"]["concurrency"], (1, 4))
        self.assertIsNotNone(aplicacao["economia"])
        self.assertIn("id", aplicacao)
        self.assertTrue(db.listar_aplicacoes(self.db_path))

    def test_agente_endpoint_fora_do_ar(self):
        with self.assertRaises(tokvia.ErroEndpoint):
            agent.aplicar_melhor_configuracao(
                url="http://127.0.0.1:9/v1", model="m",
                concorrencias=[1], requests_por_config=1, timeout=2)


class TestApi(BaseComServidores):
    def test_pagina_e_estaticos(self):
        status, corpo = pedir(self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn("Tokvia", corpo)
        self.assertIn("Aplicar melhor configuração", corpo)
        for rota in ("/style.css", "/app.js", "/api/saude"):
            status, _ = pedir(self.base + rota)
            self.assertEqual(status, 200, rota)

    def test_medicoes_vazio_depois_medir(self):
        status, corpo = pedir(self.base + "/api/medicoes")
        self.assertEqual(status, 200)
        antes = len(json.loads(corpo)["medicoes"])
        status, corpo = pedir(self.base + "/api/medir", {
            "url": self.url_endpoint, "model": "modelo-teste",
            "requests": 4, "concurrency": 2, "max_tokens": 16,
        })
        self.assertEqual(status, 200, corpo)
        medicao = json.loads(corpo)["medicao"]
        self.assertEqual(medicao["ok"], 4)
        self.assertGreater(medicao["tok_s_total"], 0)
        status, corpo = pedir(self.base + "/api/medicoes")
        self.assertEqual(len(json.loads(corpo)["medicoes"]), antes + 1)

    def test_comparar_e_historico(self):
        status, corpo = pedir(self.base + "/api/comparar", {
            "url": self.url_endpoint, "model": "modelo-teste",
            "objetivo": "custo", "concorrencias": [1, 4], "requests": 4,
            "max_tokens": 16, "custo_hora_usd": 2.0, "tokens_mes": 36000000,
        })
        self.assertEqual(status, 200, corpo)
        aplicacao = json.loads(corpo)["aplicacao"]
        self.assertIn("config_escolhida", aplicacao)
        status, corpo = pedir(self.base + "/api/historico")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(corpo)["aplicacoes"])

    def test_relatorio(self):
        status, corpo = pedir(self.base + "/api/relatorio", {
            "tok_s_antes": 100, "tok_s_depois": 200,
            "custo_hora_usd": 2.0, "tokens_mes": 36000000,
        })
        self.assertEqual(status, 200, corpo)
        eco = json.loads(corpo)["economia"]
        self.assertEqual(eco["economia_mes_usd"], 100.0)
        self.assertEqual(eco["cobranca_tokvia_mes_usd"], 20.0)
        self.assertEqual(eco["economia_liquida_mes_usd"], 80.0)

    def test_erros_claros(self):
        status, corpo = pedir(self.base + "/api/medir", {"url": "", "model": ""})
        self.assertEqual(status, 400)
        self.assertIn("erro", json.loads(corpo))
        status, _ = pedir(self.base + "/api/nao-existe")
        self.assertEqual(status, 404)
        status, corpo = pedir(self.base + "/api/medir", {
            "url": "http://127.0.0.1:9/v1", "model": "m",
            "requests": 1, "timeout": 2,
        })
        self.assertEqual(status, 502)
        self.assertIn("erro", json.loads(corpo))


if __name__ == "__main__":
    unittest.main()
