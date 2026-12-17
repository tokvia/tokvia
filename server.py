#!/usr/bin/env python3
"""Servidor Tokvia: painel web + API JSON, só biblioteca padrão.

Uso no Kali:
    python3 server.py
    # abra http://127.0.0.1:8765

API:
    GET  /api/medicoes            medições reais salvas (SQLite)
    POST /api/medir               mede um endpoint real e salva
    POST /api/comparar            agente testa configurações e escolhe a melhor
    GET  /api/historico           aplicações do agente registradas
    GET  /api/catalogo            biblioteca de modelos otimizados
    GET  /api/treinamento         receitas e conjuntos de dados
    GET  /api/planos              planos Free/PRO/Team/Enterprise + GPU/hora
    GET  /api/publico             para quem é (público -> plano -> gancho)
    POST /api/relatorio           economia em dólar (antes/depois)

A chave de API do endpoint medido vem só da variável de ambiente
TOKVIA_API_KEY no servidor. Ela nunca é salva no banco nem aparece em log.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

import agent  # noqa: E402
import tokvia  # noqa: E402
from backend import catalogo, db, planos, publico, treinamento  # noqa: E402

FRONTEND = RAIZ / "frontend"
ARQUIVOS_ESTATICOS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


def _numero(valor, padrao=None):
    try:
        return float(valor) if valor not in (None, "") else padrao
    except (TypeError, ValueError):
        return padrao


def _inteiro(valor, padrao):
    numero = _numero(valor)
    return int(numero) if numero is not None else padrao


class ServidorTokvia(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, endereco, db_path: str):
        super().__init__(endereco, HandlerTokvia)
        self.db_path = db_path


class HandlerTokvia(BaseHTTPRequestHandler):
    server: ServidorTokvia

    # ---------- utilidades ----------
    def _json(self, status: int, objeto: dict) -> None:
        corpo = json.dumps(objeto, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def _erro(self, status: int, mensagem: str) -> None:
        self._json(status, {"ok": False, "erro": mensagem})

    def _corpo_json(self) -> dict:
        tamanho = int(self.headers.get("Content-Length") or 0)
        if tamanho <= 0:
            return {}
        bruto = self.rfile.read(tamanho)
        try:
            dados = json.loads(bruto.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("Corpo da requisição não é JSON válido.") from exc
        if not isinstance(dados, dict):
            raise ValueError("Corpo da requisição deve ser um objeto JSON.")
        return dados

    def _api_key(self) -> str | None:
        # Só do ambiente do servidor. Nunca vem do navegador, nunca é salva.
        return os.environ.get("TOKVIA_API_KEY") or None

    def log_message(self, formato, *args):  # log curto, sem segredos
        sys.stderr.write(f"[tokvia] {self.command} {self.path}\n")

    # ---------- GET ----------
    def do_GET(self):  # noqa: N802
        rota = urlparse(self.path)
        if rota.path in ARQUIVOS_ESTATICOS:
            nome, tipo = ARQUIVOS_ESTATICOS[rota.path]
            arquivo = FRONTEND / nome
            if not arquivo.exists():
                return self._erro(404, f"Arquivo do painel não encontrado: {nome}")
            corpo = arquivo.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)
            return
        if rota.path == "/api/medicoes":
            limite = _inteiro(parse_qs(rota.query).get("limit", [None])[0], 100)
            medicoes = db.listar_medicoes(self.server.db_path, limite)
            return self._json(200, {"ok": True, "medicoes": medicoes})
        if rota.path == "/api/historico":
            aplicacoes = db.listar_aplicacoes(self.server.db_path)
            return self._json(200, {"ok": True, "aplicacoes": aplicacoes})
        if rota.path == "/api/catalogo":
            dados = catalogo.carregar()
            return self._json(200, {"ok": True, "catalogo": dados,
                                    "resumo": catalogo.resumo(dados)})
        if rota.path == "/api/treinamento":
            return self._json(200, {"ok": True,
                                    "treinamento": treinamento.carregar()})
        if rota.path == "/api/planos":
            return self._json(200, {"ok": True, "planos": planos.carregar()})
        if rota.path == "/api/publico":
            return self._json(200, {"ok": True, "publico": publico.carregar()})
        if rota.path == "/api/saude":
            return self._json(200, {"ok": True, "servico": "tokvia",
                                    "versao": tokvia.VERSAO})
        return self._erro(404, f"Rota não encontrada: {rota.path}")

    # ---------- POST ----------
    def do_POST(self):  # noqa: N802
        rota = urlparse(self.path).path
        try:
            dados = self._corpo_json()
        except ValueError as exc:
            return self._erro(400, str(exc))
        try:
            if rota == "/api/medir":
                return self._medir(dados)
            if rota == "/api/comparar":
                return self._comparar(dados)
            if rota == "/api/relatorio":
                return self._relatorio(dados)
            return self._erro(404, f"Rota não encontrada: {rota}")
        except tokvia.ErroEndpoint as exc:
            return self._erro(502, str(exc))
        except ValueError as exc:
            return self._erro(400, str(exc))

    def _endpoint_obrigatorio(self, dados: dict) -> tuple[str, str]:
        url = str(dados.get("url") or "").strip()
        model = str(dados.get("model") or "").strip()
        if not url or not model:
            raise ValueError("Informe 'url' e 'model' do endpoint real.")
        return url, model

    def _medir(self, dados: dict) -> None:
        url, model = self._endpoint_obrigatorio(dados)
        medicao = tokvia.medir(
            url, model, self._api_key(),
            requests=_inteiro(dados.get("requests"), 8),
            concurrency=_inteiro(dados.get("concurrency"), 1),
            max_tokens=_inteiro(dados.get("max_tokens"), 128),
            prompt=str(dados.get("prompt") or tokvia.PROMPT_PADRAO),
            timeout=_numero(dados.get("timeout"), 120.0),
            stream=bool(dados.get("stream")),
        )
        medicao["id"] = db.salvar_medicao(self.server.db_path, medicao, origem="medir")
        self._json(200, {"ok": True, "medicao": medicao})

    def _comparar(self, dados: dict) -> None:
        url, model = self._endpoint_obrigatorio(dados)
        concorrencias = dados.get("concorrencias") or [1, 4, 8, 16]
        if isinstance(concorrencias, str):
            concorrencias = [int(c) for c in concorrencias.split(",") if c.strip()]
        aplicacao = agent.aplicar_melhor_configuracao(
            url=url,
            model=model,
            api_key=self._api_key(),
            objetivo=str(dados.get("objetivo") or "custo"),
            concorrencias=[int(c) for c in concorrencias],
            requests_por_config=_inteiro(dados.get("requests"), 0),
            max_tokens=_inteiro(dados.get("max_tokens"), 128),
            prompt=str(dados.get("prompt") or tokvia.PROMPT_PADRAO),
            timeout=_numero(dados.get("timeout"), 120.0),
            stream=bool(dados.get("stream")),
            custo_hora_usd=_numero(dados.get("custo_hora_usd")),
            tokens_mes=_numero(dados.get("tokens_mes")),
            db_path=self.server.db_path,
        )
        self._json(200, {"ok": True, "aplicacao": aplicacao})

    def _relatorio(self, dados: dict) -> None:
        custo = _numero(dados.get("custo_hora_usd"))
        tokens_mes = _numero(dados.get("tokens_mes"))
        if custo is None or not tokens_mes:
            raise ValueError("Informe 'custo_hora_usd' e 'tokens_mes'.")
        tok_antes = _numero(dados.get("tok_s_antes"))
        tok_depois = _numero(dados.get("tok_s_depois"))
        # Também aceita ids de medições salvas: usa o tok/s medido de cada uma.
        if dados.get("antes_id") is not None:
            antes = db.obter_medicao(self.server.db_path, int(dados["antes_id"]))
            if not antes or not antes.get("tok_s_total"):
                raise ValueError("Medição 'antes_id' não encontrada ou sem tok/s.")
            tok_antes = antes["tok_s_total"]
        if dados.get("depois_id") is not None:
            depois = db.obter_medicao(self.server.db_path, int(dados["depois_id"]))
            if not depois or not depois.get("tok_s_total"):
                raise ValueError("Medição 'depois_id' não encontrada ou sem tok/s.")
            tok_depois = depois["tok_s_total"]
        if not tok_antes or not tok_depois:
            raise ValueError(
                "Informe 'tok_s_antes'/'tok_s_depois' ou 'antes_id'/'depois_id'.")
        economia = tokvia.calcular_economia(
            tok_antes, tok_depois, custo, tokens_mes)
        economia["rotulo"] = ("projeção sobre tok/s medidos e custo/volume "
                              "informados pelo usuário")
        self._json(200, {"ok": True, "economia": economia,
                         "tok_s_antes": tok_antes, "tok_s_depois": tok_depois})


def criar_servidor(host: str = "127.0.0.1", porta: int = 8765,
                   db_path: str = "tokvia.db") -> ServidorTokvia:
    return ServidorTokvia((host, porta), db_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="server", description="Servidor Tokvia: painel + API JSON.")
    parser.add_argument("--host", default="127.0.0.1",
                        help="Padrão 127.0.0.1 (só nesta máquina)")
    parser.add_argument("--porta", type=int, default=8765)
    parser.add_argument("--db", default="tokvia.db", help="Arquivo SQLite")
    args = parser.parse_args(argv)

    servidor = criar_servidor(args.host, args.porta, args.db)
    print(f"Tokvia rodando em http://{args.host}:{args.porta}")
    print(f"Banco de medições: {args.db}  (Ctrl+C para parar)")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor encerrado.")
    finally:
        servidor.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
