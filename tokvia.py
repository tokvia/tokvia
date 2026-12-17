#!/usr/bin/env python3
"""Tokvia — biblioteca de eficiência computacional.

Catálogo de modelos medidos de verdade, receitas de treinamento
(LoRA/QLoRA) para a GPU grátis do Kaggle, execução por API no
Replicate e o núcleo otimizador: mede, compara configurações e
cobra 20% da economia. Sem economia, sem cobrança.

Mede um endpoint real compatível com a API da OpenAI (vLLM, Ollama via /v1,
llama.cpp server, LM Studio), compara configurações de requisição e calcula
economia a partir de números medidos e custos informados pelo usuário.

Sem simulação: se o endpoint não responde, nenhum número é inventado.
Só biblioteca padrão do Python 3.10+. Nenhum pip install necessário.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import difflib
import html
import json
import os
import re
import shlex
import statistics
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSAO = "0.6.0"
# Modelo de receita Tokvia: 20% da economia. Sem economia, sem cobrança.
TAXA_COBRANCA_PADRAO = 0.20
PROMPT_PADRAO = "Explique em duas frases o que é inferência de IA."
# Conjunto fixo da guarda de qualidade (checagem simples antes/depois).
PERGUNTAS_QUALIDADE = [
    "Qual é a capital do Brasil?",
    "Explique em uma frase o que é inferência de IA.",
    "Quanto é 17 + 25? Responda só o número.",
    "Traduza 'bom dia' para inglês.",
    "Liste três cores primárias.",
]


# --------------------------------------------------------------------------
# Utilidades puras (testáveis)
# --------------------------------------------------------------------------

def normalizar_url(base: str) -> str:
    """Aceita http://host:8000, http://host:8000/v1 ou a URL completa."""
    url = base.strip().rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    if url.endswith("/v1"):
        return url + "/chat/completions"
    return url + "/v1/chat/completions"


def percentil(valores: list[float], p: float) -> float | None:
    if not valores:
        return None
    ordenados = sorted(valores)
    if len(ordenados) == 1:
        return ordenados[0]
    pos = (len(ordenados) - 1) * (p / 100.0)
    baixo = int(pos)
    alto = min(baixo + 1, len(ordenados) - 1)
    frac = pos - baixo
    return ordenados[baixo] * (1 - frac) + ordenados[alto] * frac


def resumir_latencias(latencias: list[float]) -> dict:
    if not latencias:
        return {"media_s": None, "p50_s": None, "p95_s": None, "min_s": None, "max_s": None}
    return {
        "media_s": round(statistics.fmean(latencias), 4),
        "p50_s": round(percentil(latencias, 50), 4),
        "p95_s": round(percentil(latencias, 95), 4),
        "min_s": round(min(latencias), 4),
        "max_s": round(max(latencias), 4),
    }


def estimar_tokens_por_caracteres(texto: str) -> int:
    """Estimativa grosseira (~4 caracteres/token). Sempre rotulada como estimativa."""
    return max(1, round(len(texto) / 4)) if texto else 0


def calcular_cobranca(economia_usd: float,
                      taxa_cobranca: float = TAXA_COBRANCA_PADRAO) -> float:
    """Receita Tokvia: percentual da economia. Sem economia, sem cobrança.

    Fonte única da conta dos 20%: relatório, agente e fatura
    (backend/pagamentos.py) usam esta função.
    """
    if not 0 <= taxa_cobranca < 1:
        raise ValueError("taxa de cobrança deve estar entre 0 e menos de 1 (ex.: 0.20).")
    return round(economia_usd * taxa_cobranca, 2) if economia_usd > 0 else 0.0


def calcular_economia(tok_s_antes: float, tok_s_depois: float,
                      custo_hora_usd: float, tokens_mes: float,
                      taxa_cobranca: float = TAXA_COBRANCA_PADRAO) -> dict:
    """Projeção de economia a partir de tok/s medidos e custo informado.

    Horas de servidor necessárias por mês = tokens_mes / (tok/s * 3600).
    Custo mensal = horas * custo_hora. Economia = custo_antes - custo_depois.
    """
    if tok_s_antes <= 0 or tok_s_depois <= 0:
        raise ValueError("tok/s antes e depois precisam ser maiores que zero.")
    if custo_hora_usd < 0 or tokens_mes <= 0:
        raise ValueError("custo por hora não pode ser negativo e tokens/mês deve ser > 0.")
    horas_antes = tokens_mes / (tok_s_antes * 3600)
    horas_depois = tokens_mes / (tok_s_depois * 3600)
    custo_antes = horas_antes * custo_hora_usd
    custo_depois = horas_depois * custo_hora_usd
    economia = custo_antes - custo_depois
    cobranca = calcular_cobranca(economia, taxa_cobranca)
    liquida = economia - cobranca
    return {
        "horas_mes_antes": round(horas_antes, 2),
        "horas_mes_depois": round(horas_depois, 2),
        "custo_mes_antes_usd": round(custo_antes, 2),
        "custo_mes_depois_usd": round(custo_depois, 2),
        "economia_mes_usd": round(economia, 2),
        "economia_ano_usd": round(economia * 12, 2),
        "economia_pct": round(100 * economia / custo_antes, 1) if custo_antes else 0.0,
        "ganho_velocidade_pct": round(100 * (tok_s_depois / tok_s_antes - 1), 1),
        "taxa_cobranca": taxa_cobranca,
        "cobranca_tokvia_mes_usd": round(cobranca, 2),
        "cobranca_tokvia_ano_usd": round(cobranca * 12, 2),
        "economia_liquida_mes_usd": round(liquida, 2),
        "economia_liquida_ano_usd": round(liquida * 12, 2),
    }


def escolher_melhor(resultados: list[dict], objetivo: str) -> dict | None:
    """Recomenda a melhor configuração medida.

    velocidade: menor latência média (resposta mais rápida para o usuário).
    custo: maior tok/s total (mais tokens por hora de servidor paga).
    Configurações com falha total são ignoradas.
    """
    validos = [r for r in resultados if r.get("ok", 0) > 0 and r.get("tok_s_total")]
    if not validos:
        return None
    if objetivo == "velocidade":
        return min(validos, key=lambda r: r["latencia"]["media_s"])
    return max(validos, key=lambda r: r["tok_s_total"])


# --------------------------------------------------------------------------
# Medição real contra o endpoint
# --------------------------------------------------------------------------

class ErroEndpoint(Exception):
    pass


def _uma_requisicao(url: str, corpo: dict, headers: dict, timeout: float,
                    stream: bool, retornar_texto: bool = False) -> dict:
    dados = json.dumps(corpo).encode("utf-8")
    req = urllib.request.Request(url, data=dados, headers=headers, method="POST")
    inicio = time.perf_counter()
    ttft = None
    texto = ""
    usage = None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if stream:
                for linha_bruta in resp:
                    linha = linha_bruta.decode("utf-8", errors="replace").strip()
                    if not linha.startswith("data:"):
                        continue
                    payload = linha[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        evento = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if evento.get("usage"):
                        usage = evento["usage"]
                    for escolha in evento.get("choices", []):
                        pedaco = (escolha.get("delta") or {}).get("content") or ""
                        if pedaco:
                            if ttft is None:
                                ttft = time.perf_counter() - inicio
                            texto += pedaco
            else:
                bruto = resp.read().decode("utf-8", errors="replace")
                try:
                    obj = json.loads(bruto)
                except json.JSONDecodeError as exc:
                    raise ErroEndpoint(f"Resposta não é JSON válido: {bruto[:200]}") from exc
                usage = obj.get("usage")
                escolhas = obj.get("choices") or []
                if escolhas:
                    texto = (escolhas[0].get("message") or {}).get("content") or ""
    except urllib.error.HTTPError as exc:
        detalhe = exc.read().decode("utf-8", errors="replace")[:300]
        raise ErroEndpoint(f"HTTP {exc.code} do endpoint: {detalhe}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ErroEndpoint(f"Não consegui alcançar o endpoint {url}: {exc}") from exc

    latencia = time.perf_counter() - inicio
    if usage and usage.get("completion_tokens") is not None:
        tokens_saida = int(usage["completion_tokens"])
        fonte_tokens = "usage da resposta"
    elif texto:
        tokens_saida = estimar_tokens_por_caracteres(texto)
        fonte_tokens = "estimativa por caracteres (endpoint não mandou usage)"
    else:
        tokens_saida = None
        fonte_tokens = "indisponível (sem usage e sem texto)"
    resultado = {
        "latencia_s": round(latencia, 4),
        "ttft_s": round(ttft, 4) if ttft is not None else None,
        "tokens_saida": tokens_saida,
        "fonte_tokens": fonte_tokens,
    }
    if retornar_texto:
        resultado["texto"] = texto
    return resultado


def medir(url_base: str, model: str, api_key: str | None, requests: int,
          concurrency: int, max_tokens: int, prompt: str, timeout: float = 120.0,
          stream: bool = False) -> dict:
    """Roda `requests` requisições reais e devolve o resumo medido."""
    url = normalizar_url(url_base)
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    corpo = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0,
    }
    if stream:
        corpo["stream"] = True
        corpo["stream_options"] = {"include_usage": True}

    inicio_total = time.perf_counter()
    resultados: list[dict] = []
    erros: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futuros = [pool.submit(_uma_requisicao, url, corpo, headers, timeout, stream)
                   for _ in range(requests)]
        for futuro in concurrent.futures.as_completed(futuros):
            try:
                resultados.append(futuro.result())
            except ErroEndpoint as exc:
                erros.append(str(exc))
    parede = time.perf_counter() - inicio_total

    if not resultados:
        raise ErroEndpoint(
            "Nenhuma requisição funcionou. Primeiro erro: "
            + (erros[0] if erros else "desconhecido")
            + "\nConfira se o servidor está rodando, a URL e o nome do modelo."
        )

    latencias = [r["latencia_s"] for r in resultados]
    ttfts = [r["ttft_s"] for r in resultados if r["ttft_s"] is not None]
    tokens_conhecidos = [r["tokens_saida"] for r in resultados if r["tokens_saida"] is not None]
    total_tokens = sum(tokens_conhecidos) if tokens_conhecidos else None
    fontes = sorted({r["fonte_tokens"] for r in resultados})

    return {
        "quando": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "url": url,
        "model": model,
        "config": {
            "requests": requests,
            "concurrency": concurrency,
            "max_tokens": max_tokens,
            "stream": stream,
        },
        "ok": len(resultados),
        "falhas": len(erros),
        "erros": erros[:3],
        "tempo_total_s": round(parede, 4),
        "latencia": resumir_latencias(latencias),
        "ttft_medio_s": round(statistics.fmean(ttfts), 4) if ttfts else None,
        "tokens_saida_total": total_tokens,
        "fonte_tokens": "; ".join(fontes),
        # tok/s total: tokens de saída de todas as requisições / tempo de parede.
        "tok_s_total": round(total_tokens / parede, 2) if total_tokens else None,
        "requisicoes": resultados,
    }


def salvar_medicao(medicao: dict, caminho: str) -> None:
    """Acrescenta a medição a um arquivo JSON (lista de medições)."""
    arquivo = Path(caminho)
    historico: list = []
    if arquivo.exists():
        try:
            conteudo = json.loads(arquivo.read_text(encoding="utf-8"))
            historico = conteudo if isinstance(conteudo, list) else [conteudo]
        except (json.JSONDecodeError, OSError):
            historico = []
    historico.append(medicao)
    arquivo.write_text(json.dumps(historico, ensure_ascii=False, indent=2), encoding="utf-8")


def carregar_ultima_medicao(caminho: str) -> dict:
    arquivo = Path(caminho)
    if not arquivo.exists():
        raise ErroEndpoint(f"Arquivo de medições não existe: {caminho}")
    conteudo = json.loads(arquivo.read_text(encoding="utf-8"))
    if isinstance(conteudo, list):
        if not conteudo:
            raise ErroEndpoint(f"Arquivo de medições está vazio: {caminho}")
        return conteudo[-1]
    return conteudo


def _fmt(valor, sufixo=""):
    return f"{valor}{sufixo}" if valor is not None else "—"


def imprimir_medicao(m: dict) -> None:
    lat = m["latencia"]
    print(f"Modelo: {m['model']}  |  Endpoint: {m['url']}")
    print(f"Requisições: {m['ok']} ok, {m['falhas']} falhas  |  "
          f"Concorrência: {m['config']['concurrency']}  |  max_tokens: {m['config']['max_tokens']}")
    print(f"Latência média: {_fmt(lat['media_s'], 's')}  p50: {_fmt(lat['p50_s'], 's')}  "
          f"p95: {_fmt(lat['p95_s'], 's')}")
    if m["ttft_medio_s"] is not None:
        print(f"TTFT médio (tempo até o 1º token): {m['ttft_medio_s']}s")
    print(f"Tokens de saída (total): {_fmt(m['tokens_saida_total'])}  "
          f"[{m['fonte_tokens']}]")
    print(f"Velocidade total: {_fmt(m['tok_s_total'], ' tok/s')}")


# --------------------------------------------------------------------------
# Comandos
# --------------------------------------------------------------------------

def _api_key(args) -> str | None:
    if not getattr(args, "api_key_env", None):
        return None
    chave = os.environ.get(args.api_key_env)
    if not chave:
        raise ErroEndpoint(
            f"A variável de ambiente {args.api_key_env} não está definida. "
            f"Defina antes: export {args.api_key_env}='sua-chave'"
        )
    return chave


def cmd_medir(args) -> int:
    medicao = medir(args.url, args.model, _api_key(args), args.requests,
                    args.concurrency, args.max_tokens, args.prompt,
                    timeout=args.timeout, stream=args.stream)
    imprimir_medicao(medicao)
    if args.salvar:
        salvar_medicao(medicao, args.salvar)
        print(f"Medição salva em {args.salvar}")
    return 0


def cmd_comparar(args) -> int:
    concorrencias = [int(c) for c in args.concorrencias.split(",") if c.strip()]
    chave = _api_key(args)
    resultados = []
    print(f"Testando configurações reais em {normalizar_url(args.url)} "
          f"(modelo {args.model})...\n")
    for conc in concorrencias:
        pedidos = args.requests or max(conc * 2, 4)
        try:
            m = medir(args.url, args.model, chave, pedidos, conc,
                      args.max_tokens, args.prompt, timeout=args.timeout,
                      stream=args.stream)
        except ErroEndpoint as exc:
            print(f"concorrência {conc}: FALHOU — {exc}")
            continue
        m["concorrencia_testada"] = conc
        resultados.append(m)
        if args.salvar:
            salvar_medicao(m, args.salvar)

    if not resultados:
        raise ErroEndpoint("Nenhuma configuração funcionou. Confira o endpoint.")

    print(f"{'concorrência':>12} {'tok/s total':>12} {'lat. média':>11} "
          f"{'p95':>8} {'ok/falhas':>10}")
    for m in resultados:
        print(f"{m['concorrencia_testada']:>12} {_fmt(m['tok_s_total']):>12} "
              f"{_fmt(m['latencia']['media_s'], 's'):>11} "
              f"{_fmt(m['latencia']['p95_s'], 's'):>8} "
              f"{m['ok']}/{m['falhas']:>4}")
    melhor = escolher_melhor(resultados, args.objetivo)
    if melhor:
        criterio = ("menor latência média" if args.objetivo == "velocidade"
                    else "maior tok/s total (mais tokens por hora paga)")
        print(f"\nRecomendação Tokvia (objetivo: {args.objetivo} — {criterio}): "
              f"concorrência {melhor['concorrencia_testada']}, "
              f"{melhor['tok_s_total']} tok/s, latência média "
              f"{melhor['latencia']['media_s']}s.")
        print("Nota honesta: isto compara configurações de requisição. "
              "Mudar precisão/quantização/batch do servidor exige acesso ao "
              "servidor e reiniciar o motor de inferência.")
    return 0


def cmd_relatorio(args) -> int:
    antes = carregar_ultima_medicao(args.antes)
    depois = carregar_ultima_medicao(args.depois)
    for nome, m in (("antes", antes), ("depois", depois)):
        if not m.get("tok_s_total"):
            raise ErroEndpoint(
                f"A medição '{nome}' não tem tok/s (tokens indisponíveis). "
                "Meça de novo com um endpoint que devolva usage ou texto."
            )
    eco = calcular_economia(antes["tok_s_total"], depois["tok_s_total"],
                            args.custo_hora_usd, args.tokens_mes,
                            taxa_cobranca=args.taxa_cobranca)
    print("Relatório Tokvia — projeção sobre números medidos e custo informado")
    print(f"Antes:  {antes['tok_s_total']} tok/s ({antes['model']}, {antes['quando']})")
    print(f"Depois: {depois['tok_s_total']} tok/s ({depois['model']}, {depois['quando']})")
    print(f"Ganho de velocidade: {eco['ganho_velocidade_pct']}%")
    print(f"Volume informado: {args.tokens_mes:,.0f} tokens/mês  |  "
          f"Custo do servidor: US$ {args.custo_hora_usd}/hora")
    print(f"Horas de servidor/mês: {eco['horas_mes_antes']} -> {eco['horas_mes_depois']}")
    print(f"Custo mensal: US$ {eco['custo_mes_antes_usd']} -> US$ {eco['custo_mes_depois_usd']}")
    print(f"Economia bruta projetada: US$ {eco['economia_mes_usd']}/mês "
          f"({eco['economia_pct']}%), US$ {eco['economia_ano_usd']}/ano")
    print(f"Cobrança Tokvia ({eco['taxa_cobranca']:.0%} da economia): "
          f"US$ {eco['cobranca_tokvia_mes_usd']}/mês, "
          f"US$ {eco['cobranca_tokvia_ano_usd']}/ano"
          + (" (sem economia, sem cobrança)" if eco['economia_mes_usd'] <= 0 else ""))
    print(f"Economia líquida do cliente: US$ {eco['economia_liquida_mes_usd']}/mês, "
          f"US$ {eco['economia_liquida_ano_usd']}/ano")
    print("É projeção: vale se o volume e o custo/hora informados forem reais "
          "e o tok/s medido se mantiver em produção.")
    return 0


# --------------------------------------------------------------------------
# Painel local (cores Tokvia: preto / rosa / salmão)
# --------------------------------------------------------------------------

def _pagina_painel(dados_path: str) -> str:
    linhas = ""
    vazio = True
    arquivo = Path(dados_path)
    if arquivo.exists():
        try:
            conteudo = json.loads(arquivo.read_text(encoding="utf-8"))
            medicoes = conteudo if isinstance(conteudo, list) else [conteudo]
        except (json.JSONDecodeError, OSError):
            medicoes = []
        for m in reversed(medicoes):
            vazio = False
            lat = m.get("latencia") or {}
            linhas += (
                "<tr>"
                f"<td>{html.escape(str(m.get('quando', '—')))}</td>"
                f"<td>{html.escape(str(m.get('model', '—')))}</td>"
                f"<td>{html.escape(str((m.get('config') or {}).get('concurrency', '—')))}</td>"
                f"<td class='num'>{_fmt(m.get('tok_s_total'))}</td>"
                f"<td class='num'>{_fmt(lat.get('media_s'), 's')}</td>"
                f"<td class='num'>{_fmt(lat.get('p95_s'), 's')}</td>"
                f"<td class='num'>{_fmt(m.get('ttft_medio_s'), 's')}</td>"
                f"<td>{m.get('ok', '—')}/{m.get('falhas', '—')}</td>"
                "</tr>"
            )
    corpo = (
        "<p class='vazio'>Nenhuma medição salva ainda.<br>"
        "Rode: <code>python3 tokvia.py medir --url http://localhost:11434/v1 "
        "--model llama3.1 --salvar tokvia-medicoes.json</code></p>"
        if vazio else
        "<table><thead><tr><th>Quando (UTC)</th><th>Modelo</th><th>Concorrência</th>"
        "<th>tok/s total</th><th>Latência média</th><th>p95</th><th>TTFT médio</th>"
        f"<th>ok/falhas</th></tr></thead><tbody>{linhas}</tbody></table>"
    )
    return f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tokvia — medições reais</title>
<style>
 body{{background:#0b0b0f;color:#f2f2f5;font-family:system-ui,sans-serif;margin:0;padding:24px}}
 h1{{color:#ff4fa3;margin:0 0 4px}} .sub{{color:#9a9aa5;margin:0 0 20px}}
 table{{width:100%;border-collapse:collapse;background:#14141b;border:1px solid #2a2a35}}
 th{{text-align:left;color:#ffb59d;font-size:12px;text-transform:uppercase;padding:10px}}
 td{{padding:10px;border-top:1px solid #23232e}} .num{{color:#ffd9c9;font-variant-numeric:tabular-nums}}
 .vazio{{background:#14141b;border:1px dashed #ff4fa3;padding:20px;border-radius:8px;line-height:1.7}}
 code{{color:#ffb59d}}
</style></head><body>
<h1>Tokvia</h1>
<p class="sub">Medições reais salvas em {html.escape(dados_path)} — nenhum dado simulado.</p>
{corpo}
</body></html>"""


def cmd_servir(args) -> int:
    dados_path = args.dados

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            pagina = _pagina_painel(dados_path).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(pagina)))
            self.end_headers()
            self.wfile.write(pagina)

        def log_message(self, *a):  # silêncio no terminal
            pass

    servidor = ThreadingHTTPServer(("127.0.0.1", args.porta), Handler)
    print(f"Painel Tokvia em http://127.0.0.1:{args.porta}  (Ctrl+C para parar)")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nPainel encerrado.")
    return 0


# --------------------------------------------------------------------------
# Demo: servidor de teste local (NÃO é modelo de IA real)
# --------------------------------------------------------------------------

class _ServidorTesteHandler(BaseHTTPRequestHandler):
    """Endpoint OpenAI-compatível de teste, só para validar a instalação.

    Responde texto fixo com um pequeno atraso artificial, para a medição
    HTTP local ter latência mensurável. Não roda modelo nenhum.
    """

    atraso_s = 0.03

    def do_POST(self):  # noqa: N802
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"erro": "rota nao encontrada"}')
            return
        tamanho = int(self.headers.get("Content-Length", 0))
        try:
            corpo = json.loads(self.rfile.read(tamanho) or b"{}")
        except json.JSONDecodeError:
            corpo = {}
        mensagens = corpo.get("messages") or []
        pergunta = (mensagens[-1].get("content") if mensagens else "") or ""
        texto = _resposta_servidor_teste(pergunta)
        tokens = max(1, len(texto.split()))
        time.sleep(self.atraso_s)
        if corpo.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for pedaco in texto.split(" "):
                evento = {"choices": [{"delta": {"content": pedaco + " "}}]}
                self.wfile.write(f"data: {json.dumps(evento, ensure_ascii=False)}\n\n".encode())
            final = {"choices": [], "usage": {"completion_tokens": tokens,
                                              "prompt_tokens": len(pergunta.split())}}
            self.wfile.write(f"data: {json.dumps(final)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        resposta = {
            "id": "tokvia-servidor-de-teste",
            "object": "chat.completion",
            "model": corpo.get("model") or "tokvia-teste",
            "choices": [{"message": {"role": "assistant", "content": texto},
                         "finish_reason": "stop"}],
            "usage": {"completion_tokens": tokens,
                      "prompt_tokens": len(pergunta.split()),
                      "total_tokens": tokens + len(pergunta.split())},
        }
        dados = json.dumps(resposta, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def log_message(self, *a):
        pass


def _resposta_servidor_teste(pergunta: str) -> str:
    """Respostas fixas do servidor de teste (não é IA, é texto pronto)."""
    p = pergunta.lower()
    if "capital do brasil" in p:
        return "A capital do Brasil é Brasília."
    if "17 + 25" in p or "17+25" in p:
        return "42"
    if "bom dia" in p:
        return "Good morning."
    if "cores primárias" in p or "cores primarias" in p:
        return "Vermelho, azul e amarelo."
    if "inferência" in p or "inferencia" in p:
        return ("Inferência é o modelo de IA já treinado respondendo a uma "
                "pergunta nova, gerando tokens um a um.")
    return ("Resposta do servidor de teste local da Tokvia. "
            "Isto valida a instalação; não é um modelo de IA real.")


def iniciar_servidor_teste(porta: int = 0):
    """Sobe o servidor de teste em 127.0.0.1. Devolve (servidor, url_base).

    porta=0 escolhe uma porta livre automaticamente. Quem chama deve
    encerrar com servidor.shutdown() ao terminar.
    """
    servidor = ThreadingHTTPServer(("127.0.0.1", porta), _ServidorTesteHandler)
    thread = threading.Thread(target=servidor.serve_forever, daemon=True)
    thread.start()
    return servidor, f"http://127.0.0.1:{servidor.server_address[1]}/v1"


def executar_demo(porta: int = 0, requests: int = 8,
                  concorrencias: tuple[int, ...] = (1, 2, 4),
                  salvar: str | None = None) -> dict:
    """Roda medir + comparar contra o servidor de teste local.

    Os números são medições HTTP reais contra o servidor de teste local —
    servem para provar que a Tokvia funciona na máquina, NÃO são números
    de inferência de um modelo de IA.
    """
    servidor, url = iniciar_servidor_teste(porta)
    try:
        print("=" * 64)
        print("Tokvia demo — servidor de TESTE local")
        print("=" * 64)
        print("ATENÇÃO: isto NÃO é um modelo de IA real. É um servidor de")
        print("teste local, só para validar que a Tokvia está funcionando")
        print("na sua máquina, sem precisar de Ollama, vLLM ou GPU.")
        print("Os números abaixo são medições HTTP reais contra esse")
        print("servidor de teste — não são velocidade de inferência.\n")
        print(f"Servidor de teste em {url}\n")

        print("1) Medindo (medir)...")
        medicao = medir(url, "tokvia-teste", None, requests=requests,
                        concurrency=2, max_tokens=64, prompt=PROMPT_PADRAO)
        imprimir_medicao(medicao)
        if salvar:
            salvar_medicao(medicao, salvar)

        print("\n2) Comparando configurações (comparar)...")
        resultados = []
        for conc in concorrencias:
            m = medir(url, "tokvia-teste", None,
                      requests=max(conc * 2, 4), concurrency=conc,
                      max_tokens=64, prompt=PROMPT_PADRAO)
            m["concorrencia_testada"] = conc
            resultados.append(m)
            if salvar:
                salvar_medicao(m, salvar)
        print(f"{'concorrência':>12} {'tok/s total':>12} {'lat. média':>11} {'ok/falhas':>10}")
        for m in resultados:
            print(f"{m['concorrencia_testada']:>12} {_fmt(m['tok_s_total']):>12} "
                  f"{_fmt(m['latencia']['media_s'], 's'):>11} "
                  f"{m['ok']}/{m['falhas']:>4}")
        melhor = escolher_melhor(resultados, "custo")
        if melhor:
            print(f"\nMelhor configuração no teste: concorrência "
                  f"{melhor['concorrencia_testada']} "
                  f"({melhor['tok_s_total']} tok/s do servidor de teste).")

        print("\n3) Guarda de qualidade (checagem simples)...")
        respostas = coletar_respostas(url, "tokvia-teste", None)
        qualidade = comparar_qualidade(respostas, respostas)
        print(f"Similaridade média consigo mesmo: "
              f"{qualidade['similaridade_media']:.0%} "
              f"({'ALERTA' if qualidade['alerta'] else 'OK'})")

        print("\nDemo OK: a Tokvia está funcionando nesta máquina.")
        print("Próximo passo (modelo real): suba o Ollama e rode")
        print("  python3 tokvia.py medir --url http://localhost:11434/v1 "
              "--model llama3.1")
        return {"url": url, "medicao": medicao, "resultados": resultados,
                "melhor": melhor, "qualidade": qualidade}
    finally:
        servidor.shutdown()
        servidor.server_close()


def cmd_demo(args) -> int:
    executar_demo(porta=args.porta, requests=args.requests, salvar=args.salvar)
    return 0


# --------------------------------------------------------------------------
# Instalar: verifica a máquina e diz OK/erro em pt-BR
# --------------------------------------------------------------------------

def verificar_instalacao(pasta_dados: str = "dados",
                         executar_testes: bool = True,
                         raiz: str | Path | None = None) -> dict:
    """Verifica Python, arquivos, importação e (opcional) roda os testes."""
    raiz_path = Path(raiz) if raiz else Path(__file__).resolve().parent
    verificacoes: list[dict] = []

    def registrar(nome: str, ok: bool, detalhe: str) -> None:
        verificacoes.append({"nome": nome, "ok": bool(ok), "detalhe": detalhe})

    versao = sys.version_info
    registrar("Python 3.10 ou mais novo", versao >= (3, 10),
              f"Python {versao.major}.{versao.minor}.{versao.micro} em {sys.executable}")
    for arquivo in ("tokvia.py", "agent.py", "server.py",
                    "backend/db.py", "frontend/index.html"):
        registrar(f"Arquivo {arquivo}", (raiz_path / arquivo).exists(),
                  str(raiz_path / arquivo))
    try:
        pasta = Path(pasta_dados)
        if not pasta.is_absolute():
            pasta = raiz_path / pasta
        pasta.mkdir(parents=True, exist_ok=True)
        registrar("Pasta de dados", pasta.is_dir(), str(pasta))
    except OSError as exc:
        registrar("Pasta de dados", False, f"não consegui criar: {exc}")
    try:
        eco = calcular_economia(100, 200, 2.0, 36_000_000)
        registrar("Importação e cálculo (20% da economia)",
                  eco["cobranca_tokvia_mes_usd"] == 20.0,
                  f"Tokvia {VERSAO}, cobrança de teste US$ "
                  f"{eco['cobranca_tokvia_mes_usd']}/mês")
    except Exception as exc:  # noqa: BLE001 - queremos o erro na tela
        registrar("Importação e cálculo (20% da economia)", False, str(exc))

    testes_ok = None
    if executar_testes:
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                cwd=str(raiz_path), capture_output=True, text=True, timeout=300)
            testes_ok = proc.returncode == 0
            ultima = (proc.stderr or proc.stdout).strip().splitlines()
            registrar("Testes automatizados", testes_ok,
                      ultima[-1] if ultima else f"código de saída {proc.returncode}")
        except (OSError, subprocess.TimeoutExpired) as exc:
            testes_ok = False
            registrar("Testes automatizados", False, str(exc))

    return {"ok": all(v["ok"] for v in verificacoes),
            "verificacoes": verificacoes, "testes_ok": testes_ok}


def cmd_instalar(args) -> int:
    print(f"Tokvia {VERSAO} — verificando a instalação...\n")
    resultado = verificar_instalacao(pasta_dados=args.pasta,
                                     executar_testes=not args.sem_testes)
    for v in resultado["verificacoes"]:
        print(f"  [{'OK' if v['ok'] else 'ERRO'}] {v['nome']} — {v['detalhe']}")
    if resultado["ok"]:
        print("\nInstalação OK. Para ver funcionando agora, sem modelo real:")
        print("  python3 tokvia.py demo")
        return 0
    print("\nAlgo falhou acima. Corrija o item com ERRO e rode de novo:")
    print("  python3 tokvia.py instalar")
    return 2


# --------------------------------------------------------------------------
# Aplicar: gera script de lançamento (vLLM/Ollama), sem executar sozinho
# --------------------------------------------------------------------------

def gerar_script_aplicar(model: str, concorrencia: int,
                         max_model_len: int | None = None,
                         gpu_memory_utilization: float | None = None,
                         motor: str = "ambos", porta_vllm: int = 8000,
                         quantizacao: str | None = None) -> str:
    """Gera o aplicar.sh com os parâmetros recomendados.

    O script NÃO roda sozinho: quem executa é o usuário, no servidor dele,
    escolhendo o motor: ./aplicar.sh vllm   ou   ./aplicar.sh ollama
    """
    if motor not in ("ambos", "vllm", "ollama"):
        raise ValueError("motor deve ser 'ambos', 'vllm' ou 'ollama'.")
    if int(concorrencia) < 1:
        raise ValueError("concorrência deve ser pelo menos 1.")
    if max_model_len is not None and int(max_model_len) < 128:
        raise ValueError("max-model-len deve ser pelo menos 128.")
    if gpu_memory_utilization is not None and not 0 < gpu_memory_utilization <= 1:
        raise ValueError("gpu-memory-utilization deve estar entre 0 e 1 (ex.: 0.90).")

    modelo_q = shlex.quote(model)
    linhas_vllm = [
        "    exec python3 -m vllm.entrypoints.openai.api_server \\",
        f"      --model {modelo_q} \\",
        f"      --port {int(porta_vllm)} \\",
        f"      --max-num-seqs {int(concorrencia)}",
    ]
    if max_model_len:
        linhas_vllm[-1] += " \\"
        linhas_vllm.append(f"      --max-model-len {int(max_model_len)}")
    if gpu_memory_utilization is not None:
        linhas_vllm[-1] += " \\"
        linhas_vllm.append(
            f"      --gpu-memory-utilization {gpu_memory_utilization}")
    if quantizacao:
        linhas_vllm[-1] += " \\"
        linhas_vllm.append(f"      --quantization {shlex.quote(quantizacao)}")

    bloco_vllm = "\n".join(linhas_vllm)
    bloco_ollama = "\n".join([
        f"    export OLLAMA_NUM_PARALLEL={int(concorrencia)}",
        "    # No Ollama, o tamanho de contexto (max-model-len) fica no",
        "    # Modelfile do modelo (parâmetro num_ctx), não no 'ollama serve'.",
        f"    ollama pull {modelo_q}",
        "    exec ollama serve",
    ])

    casos = []
    if motor in ("ambos", "vllm"):
        casos.append(f"  vllm)\n{bloco_vllm}\n    ;;")
    if motor in ("ambos", "ollama"):
        casos.append(f"  ollama)\n{bloco_ollama}\n    ;;")
    casos_txt = "\n".join(casos)

    return f"""#!/usr/bin/env bash
# aplicar.sh — gerado pela Tokvia {VERSAO} a partir da melhor configuração medida.
# Modelo: {model} | Concorrência recomendada: {int(concorrencia)}
#
# ATENÇÃO: este script sobe o servidor de inferência com os parâmetros
# recomendados. Ele só roda se VOCÊ executar, no seu servidor:
#   ./aplicar.sh vllm      (sobe o vLLM na porta {int(porta_vllm)})
#   ./aplicar.sh ollama    (sobe o Ollama com paralelismo recomendado)
# A Tokvia não executa isto sozinha e não reinicia servidor de ninguém.
set -euo pipefail

MOTOR="${{1:-}}"
case "$MOTOR" in
{casos_txt}
  *)
    echo "Uso: $0 vllm|ollama" >&2
    exit 1
    ;;
esac
"""


def salvar_script_aplicar(caminho: str, **kwargs) -> str:
    """Gera e salva o aplicar.sh executável. Devolve o conteúdo."""
    conteudo = gerar_script_aplicar(**kwargs)
    arquivo = Path(caminho)
    arquivo.write_text(conteudo, encoding="utf-8")
    arquivo.chmod(0o755)
    return conteudo


def confirmar_e_executar(caminho: str, motor: str, confirmacao: str,
                         runner=subprocess.run) -> bool:
    """Só executa o script se a confirmação for exatamente 'APLICAR'."""
    if confirmacao.strip() != "APLICAR":
        return False
    runner(["bash", caminho, motor], check=False)
    return True


def _config_da_medicao(caminho: str, objetivo: str) -> dict:
    """Lê medições salvas (JSON) e devolve a melhor configuração medida."""
    arquivo = Path(caminho)
    if not arquivo.exists():
        raise ErroEndpoint(f"Arquivo de medições não existe: {caminho}")
    conteudo = json.loads(arquivo.read_text(encoding="utf-8"))
    medicoes = conteudo if isinstance(conteudo, list) else [conteudo]
    for m in medicoes:
        if "concorrencia_testada" not in m:
            m["concorrencia_testada"] = (m.get("config") or {}).get("concurrency", 1)
    melhor = escolher_melhor(medicoes, objetivo)
    if not melhor:
        raise ErroEndpoint(
            "Nenhuma medição válida no arquivo. Rode 'comparar' antes, "
            "salvando com --salvar.")
    return melhor


def cmd_aplicar(args) -> int:
    model = args.model
    concorrencia = args.concorrencia
    if args.medicoes:
        melhor = _config_da_medicao(args.medicoes, args.objetivo)
        concorrencia = concorrencia or melhor["concorrencia_testada"]
        model = model or melhor.get("model")
        print(f"Melhor configuração medida ({args.objetivo}): concorrência "
              f"{melhor['concorrencia_testada']}, {melhor.get('tok_s_total')} tok/s, "
              f"latência média {(melhor.get('latencia') or {}).get('media_s')}s.")
    if not model or not concorrencia:
        raise ErroEndpoint(
            "Informe --model e --concorrencia, ou --medicoes com medições "
            "salvas do comando 'comparar'.")
    conteudo = salvar_script_aplicar(
        args.saida, model=model, concorrencia=int(concorrencia),
        max_model_len=args.max_model_len,
        gpu_memory_utilization=args.gpu_memory_utilization,
        motor=args.motor, porta_vllm=args.porta_vllm,
        quantizacao=args.quantizacao)
    print(f"\nScript salvo em {args.saida} (não foi executado):\n")
    print(conteudo)
    print("Para aplicar no seu servidor, você executa:")
    comando = args.saida if "/" in args.saida else f"./{args.saida}"
    print(f"  {comando} vllm     # ou: {comando} ollama")
    print("Limite honesto: a Tokvia gera o comando com os parâmetros "
          "recomendados; quem sobe/reinicia o motor é você, no seu servidor.")
    if args.executar:
        if args.motor == "ambos":
            raise ErroEndpoint(
                "Com --executar, escolha o motor: --motor vllm ou --motor ollama.")
        print(f"\nVocê pediu --executar ({args.motor}). Isto vai subir o "
              "servidor de inferência nesta máquina.")
        confirmacao = input("Digite APLICAR para confirmar: ")
        if confirmar_e_executar(args.saida, args.motor, confirmacao):
            print("Script executado.")
        else:
            print("Não confirmado. Nada foi executado.")
    return 0


# --------------------------------------------------------------------------
# Guarda de qualidade: checagem simples antes/depois (não é avaliação total)
# --------------------------------------------------------------------------

def _normalizar_texto(texto: str) -> list[str]:
    sem_acento = unicodedata.normalize("NFKD", texto.lower())
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", sem_acento)


def similaridade_texto(a: str, b: str) -> float:
    """Similaridade simples 0..1: média de Jaccard de palavras e difflib."""
    palavras_a, palavras_b = set(_normalizar_texto(a)), set(_normalizar_texto(b))
    if not palavras_a and not palavras_b:
        return 1.0
    if not palavras_a or not palavras_b:
        return 0.0
    jaccard = len(palavras_a & palavras_b) / len(palavras_a | palavras_b)
    sequencia = difflib.SequenceMatcher(
        None, " ".join(_normalizar_texto(a)), " ".join(_normalizar_texto(b))).ratio()
    return round((jaccard + sequencia) / 2, 4)


def comparar_qualidade(antes: list[dict], depois: list[dict],
                       tolerancia: float = 0.20) -> dict:
    """Compara respostas antes/depois pergunta a pergunta.

    alerta=True se a degradação média (1 - similaridade) passar da
    tolerância. É uma checagem simples de texto, não uma avaliação
    completa de qualidade do modelo.
    """
    if not 0 <= tolerancia <= 1:
        raise ValueError("tolerância deve estar entre 0 e 1 (ex.: 0.20 = 20%).")
    por_pergunta_depois = {d.get("pergunta"): d.get("resposta", "") for d in depois}
    itens = []
    for item in antes:
        pergunta = item.get("pergunta")
        resp_antes = item.get("resposta", "")
        resp_depois = por_pergunta_depois.get(pergunta, "")
        itens.append({
            "pergunta": pergunta,
            "resposta_antes": resp_antes,
            "resposta_depois": resp_depois,
            "similaridade": similaridade_texto(resp_antes, resp_depois),
        })
    media = (round(statistics.fmean(i["similaridade"] for i in itens), 4)
             if itens else 0.0)
    degradacao = round(1 - media, 4)
    return {
        "itens": itens,
        "similaridade_media": media,
        "degradacao": degradacao,
        "tolerancia": tolerancia,
        "alerta": degradacao > tolerancia,
        "rotulo": ("checagem simples de similaridade de texto; "
                   "não é avaliação completa de qualidade"),
    }


def coletar_respostas(url_base: str, model: str, api_key: str | None = None,
                      perguntas: list[str] | None = None,
                      max_tokens: int = 128, timeout: float = 120.0) -> list[dict]:
    """Pergunta o conjunto fixo ao endpoint real e devolve as respostas."""
    url = normalizar_url(url_base)
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    respostas = []
    for pergunta in (perguntas or PERGUNTAS_QUALIDADE):
        corpo = {"model": model,
                 "messages": [{"role": "user", "content": pergunta}],
                 "max_tokens": max_tokens, "temperature": 0}
        r = _uma_requisicao(url, corpo, headers, timeout, stream=False,
                            retornar_texto=True)
        respostas.append({"pergunta": pergunta, "resposta": r.get("texto", ""),
                          "latencia_s": r["latencia_s"]})
    return respostas


def _carregar_respostas_json(caminho: str) -> list[dict]:
    arquivo = Path(caminho)
    if not arquivo.exists():
        raise ErroEndpoint(f"Arquivo de respostas não existe: {caminho}")
    conteudo = json.loads(arquivo.read_text(encoding="utf-8"))
    if isinstance(conteudo, dict):
        conteudo = conteudo.get("respostas") or conteudo.get("itens") or []
    respostas = []
    for item in conteudo:
        if isinstance(item, str):
            respostas.append({"pergunta": None, "resposta": item})
        else:
            respostas.append({
                "pergunta": item.get("pergunta"),
                "resposta": item.get("resposta", item.get("resposta_antes", "")),
            })
    if not respostas:
        raise ErroEndpoint(f"Nenhuma resposta encontrada em {caminho}.")
    return respostas


def cmd_qualidade(args) -> int:
    chave = _api_key(args)
    if args.antes_json:
        antes = _carregar_respostas_json(args.antes_json)
    elif args.antes_url:
        antes = coletar_respostas(
            args.antes_url, args.antes_model or args.model, chave,
            max_tokens=args.max_tokens, timeout=args.timeout)
        if args.salvar_antes:
            Path(args.salvar_antes).write_text(
                json.dumps(antes, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Respostas 'antes' salvas em {args.salvar_antes}")
    else:
        raise ErroEndpoint("Informe --antes-url (endpoint) ou --antes-json (arquivo).")
    if args.depois_json:
        depois = _carregar_respostas_json(args.depois_json)
    elif args.depois_url:
        depois = coletar_respostas(
            args.depois_url, args.depois_model or args.model, chave,
            max_tokens=args.max_tokens, timeout=args.timeout)
    else:
        raise ErroEndpoint("Informe --depois-url (endpoint) ou --depois-json (arquivo).")

    resultado = comparar_qualidade(antes, depois, tolerancia=args.tolerancia)
    print("Guarda de qualidade Tokvia — checagem simples de similaridade")
    print("(não é avaliação completa de qualidade do modelo)\n")
    for item in resultado["itens"]:
        print(f"  {item['similaridade']:.0%}  {item['pergunta']}")
        print(f"       antes:  {item['resposta_antes'][:90]}")
        print(f"       depois: {item['resposta_depois'][:90]}")
    print(f"\nSimilaridade média: {resultado['similaridade_media']:.0%} | "
          f"degradação: {resultado['degradacao']:.0%} | "
          f"tolerância: {args.tolerancia:.0%}")
    if resultado["alerta"]:
        print("ALERTA: as respostas mudaram mais que a tolerância. "
              "Confira antes de aplicar a configuração nova.")
    else:
        print("OK: respostas parecidas com as de antes, dentro da tolerância.")
    if args.salvar:
        Path(args.salvar).write_text(
            json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Resultado salvo em {args.salvar}")
    return 3 if resultado["alerta"] else 0


def cmd_fatura(args) -> int:
    """Fatura dos 20% da economia. Sem chave/confirmação: só simulação."""
    from backend import pagamentos

    fatura = pagamentos.gerar_fatura(
        args.economia_mensal, provedor=args.provedor, metodo=args.metodo,
        taxa_cobranca=args.taxa_cobranca, moeda=args.moeda,
        cambio=args.cambio, cliente=args.cliente,
        cliente_email=args.cliente_email)
    print("Fatura Tokvia — 20% da economia, sem economia sem cobrança")
    print(f"Economia mensal medida: US$ {fatura['economia_mensal_usd']:.2f}")
    print(f"Cobrança Tokvia ({fatura['taxa_cobranca']:.0%}): "
          f"US$ {fatura['cobranca_usd']:.2f}")
    print(f"Economia líquida do cliente: "
          f"US$ {fatura['economia_liquida_cliente_usd']:.2f}")
    print(f"Provedor: {fatura['provedor_rotulo']} | Método: {fatura['metodo_rotulo']} "
          f"| Vencimento: {fatura['vencimento']}")
    if fatura["moeda"] != "USD":
        print(f"Valor da fatura: {fatura['moeda']} {fatura['valor']:.2f}"
              + (f" (câmbio {fatura['cambio_aplicado']})"
                 if fatura["cambio_aplicado"] else
                 " (ATENÇÃO: valor ainda em dólar; informe --cambio para converter)"))
    if fatura["nada_a_cobrar"]:
        print("Sem economia, sem cobrança: fatura US$ 0. Nada a enviar.")
        return 0
    requisicao = pagamentos.montar_requisicao(fatura)
    if not args.enviar:
        print("\nSIMULAÇÃO — pagamento ainda não ativado, nada foi enviado.")
        print(f"Requisição que seria feita: {requisicao['metodo_http']} {requisicao['url']}")
        print(json.dumps(requisicao["payload"], ensure_ascii=False, indent=2))
        print("Para cobrar de verdade: configure a chave do provedor no ambiente "
              "e rode de novo com --enviar. Veja docs/PAGAMENTOS.md.")
        return 0
    if not pagamentos.chave_configurada(args.provedor):
        env = pagamentos.PROVEDORES[args.provedor]["env_chave"]
        print(f"\nSIMULAÇÃO — chave não configurada ({env} não definida no ambiente).")
        print("Nada foi enviado. Veja docs/PAGAMENTOS.md para ativar.")
        return 0
    print(f"\nVocê vai cobrar {fatura['moeda']} {fatura['valor']:.2f} via "
          f"{fatura['provedor_rotulo']} ({fatura['metodo_rotulo']}).")
    confirmacao = input("Digite COBRAR para confirmar: ").strip()
    resultado = pagamentos.enviar_fatura(fatura, confirmacao)
    if resultado["enviado"]:
        print(f"Cobrança criada no provedor (HTTP {resultado['status_http']}).")
        if resultado.get("url_pagamento"):
            print(f"Link de pagamento: {resultado['url_pagamento']}")
        return 0
    print(resultado["motivo"])
    return 0 if resultado["simulacao"] else 2



def cmd_catalogo(args) -> int:
    """Biblioteca de modelos otimizados: listar e importar medição real."""
    from backend import catalogo as cat

    caminho = args.catalogo or str(cat.CAMINHO_PADRAO)
    dados = cat.carregar(caminho)
    if args.acao == "importar":
        if not args.arquivo:
            raise ValueError("Informe o arquivo: tokvia.py catalogo importar resultado.json")
        resultado = json.loads(Path(args.arquivo).read_text(encoding="utf-8"))
        entrada = cat.importar_resultado(dados, resultado)
        cat.salvar(dados, caminho)
        print(f"Importado no catálogo: {entrada['modelo']} — "
              f"{entrada['tok_s_medido']} tok/s medidos "
              f"(fonte: {entrada['fonte_medicao']}, "
              f"hardware: {entrada.get('hardware') or 'não informado'})")
        if entrada.get("custo_1m_tokens_usd") is not None:
            print(f"Custo estimado: US$ {entrada['custo_1m_tokens_usd']:.4f} "
                  "por 1M tokens de saída")
        else:
            print("Custo por 1M tokens: não calculado "
                  "(custo/hora da GPU não informado na medição)")
        return 0
    modelos = cat.buscar(dados, termo=args.busca or "", status=args.status)
    print("Biblioteca Tokvia de modelos otimizados")
    print("Kaggle mede/treina na GPU grátis · Replicate roda por API · "
          "Tokvia otimiza e cobra 20% da economia\n")
    for m in modelos:
        if m.get("status") == cat.STATUS_MEDIDO:
            custo = (f"US$ {m['custo_1m_tokens_usd']:.4f}/1M tokens"
                     if m.get("custo_1m_tokens_usd") is not None
                     else "custo/1M não calculado (sem custo/hora)")
            print(f"[MEDIDO] {m['modelo']} ({m.get('tamanho') or '?'}, "
                  f"{m.get('licenca') or 'licença?'}) — "
                  f"{m['tok_s_medido']} tok/s, latência média "
                  f"{m.get('latencia_media_s')}s, {custo}")
            print(f"         fonte: {m.get('fonte_medicao')} · "
                  f"{m.get('hardware') or ''} · {m.get('medido_em') or ''}")
        else:
            print(f"[AGUARDANDO GPU] {m['modelo']} "
                  f"({m.get('tamanho') or '?'}, {m.get('licenca') or 'licença?'}) "
                  "— sem medição ainda, nenhum número inventado")
    resumo = cat.resumo(dados)
    print(f"\nTotal: {resumo['total']} modelos · {resumo['medidos']} medido(s) · "
          f"{resumo['aguardando_medicao_gpu']} aguardando medição em GPU")
    if resumo["ranking_custo"]:
        print("Ranking por custo (mais barato primeiro): "
              + ", ".join(resumo["ranking_custo"]))
    return 0


def cmd_treinar(args) -> int:
    """Biblioteca de treinamento: receitas LoRA/QLoRA/fine-tuning."""
    from backend import treinamento

    dados = treinamento.carregar()
    receitas = treinamento.buscar_receitas(dados, metodo=args.metodo,
                                           termo=args.busca or "")
    print("Biblioteca de treinamento Tokvia")
    print("Fluxo: Kaggle treina na GPU grátis -> Tokvia mede e cataloga "
          "-> Replicate roda por API -> 20% da economia\n")
    for r in receitas:
        print(f"[{r['metodo'].upper()}] {r['nome']} — base {r['modelo_base']}")
        print(f"         tarefa: {r['tarefa']} · dados: {r['formato_dados']}")
        print(f"         status: {r['status']} · {r['nota']}")
        print(f"         no Kaggle: {treinamento.comando_kaggle(r)}")
    print("\nConjuntos de dados (formato definido, conteúdo é de quem treina):")
    for d in dados["conjuntos_dados"]:
        print(f"- {d['nome']}: {d['formato']} · {d['nota']}")
    print("\nLimites honestos do Kaggle:")
    for limite in dados["limites_kaggle"]:
        print(f"- {limite}")
    return 0


def cmd_rodar(args) -> int:
    """Roda modelo no Replicate (paga por segundo de GPU, repasse)."""
    from backend import replicate

    if not replicate.chave_configurada():
        print("Replicate ainda não ativado: nada foi executado.")
        print(f"Para ativar: crie a conta no Replicate, pegue o token e rode")
        print(f"  export {replicate.ENV_CHAVE}=seu-token")
        print("Nunca cole o token em chat nem no código. "
              "O Replicate cobra por segundo de GPU do modelo (repasse); "
              "a Tokvia cobra 20% da economia da otimização.")
        return 0
    resultado = replicate.rodar(args.modelo, args.prompt,
                                max_tokens=args.max_tokens)
    if not resultado.get("executado"):
        print(resultado.get("motivo", "Não executado."))
        return 0
    print(f"Status: {resultado.get('status')} · "
          f"tempo: {resultado.get('tempo_s')}s")
    if resultado.get("saida"):
        print("\n" + str(resultado["saida"]))
    if resultado.get("erro") or resultado.get("motivo"):
        print(resultado.get("erro") or resultado.get("motivo"))
    print("\n" + resultado.get("nota_custo", ""))
    return 0 if resultado.get("status") == "succeeded" else 2


def cmd_planos(args) -> int:
    """Planos da biblioteca: Free, PRO, Team, Enterprise + GPU/hora + 20%."""
    from backend import planos

    dados = planos.carregar()
    print("Planos Tokvia — biblioteca de eficiência computacional")
    print("Cada modelo com etiqueta de custo medido. Biblioteca pública "
          "grátis; modelo privado e segurança são pagos.\n")
    for plano in dados["planos"]:
        print(f"[{plano['nome']}] {plano['rotulo_preco']} — {plano['para_quem']}")
        for item in plano["inclui"]:
            print(f"         - {item}")
    gpu = dados["gpu_por_hora"]
    print(f"\n{gpu['rotulo']}")
    print(gpu["como_funciona"])
    for ref in gpu["referencias"]:
        print(f"- {ref['uso']}: {ref['preco']}")
    print(f"\nDiferencial Tokvia: {dados['diferencial']['nome']}. "
          f"{dados['diferencial']['descricao']}")
    if args.plano:
        conta = planos.calcular_assinatura(dados, args.plano, args.pessoas)
        print(f"\nConta da assinatura (simulação, nada é cobrado): "
              f"{conta['rotulo']}")
    if args.horas_gpu is not None:
        print("Conta da GPU (referência, nada é cobrado): "
              + planos.estimar_gpu(dados, args.horas_gpu)["rotulo"])
    print(f"\n{dados['aviso']}")
    return 0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _args_endpoint(p: argparse.ArgumentParser) -> None:
    p.add_argument("--url", required=True,
                   help="URL do endpoint, ex.: http://localhost:8000/v1 (vLLM) "
                        "ou http://localhost:11434/v1 (Ollama)")
    p.add_argument("--model", required=True, help="Nome do modelo no servidor")
    p.add_argument("--api-key-env", default=None,
                   help="Nome da variável de ambiente com a chave (nunca passe a chave direto)")
    p.add_argument("--max-tokens", type=int, default=128)
    p.add_argument("--prompt", default=PROMPT_PADRAO)
    p.add_argument("--timeout", type=float, default=120.0)
    p.add_argument("--stream", action="store_true",
                   help="Usa streaming e mede TTFT (tempo até o 1º token)")
    p.add_argument("--salvar", default=None,
                   help="Arquivo JSON para salvar a(s) medição(ões)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tokvia",
        description="Tokvia — mede inferência real, compara configurações e "
                    "calcula economia. Sem simulação.")
    parser.add_argument("--version", action="version", version=f"Tokvia {VERSAO}")
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("medir", help="Mede um endpoint real compatível com OpenAI")
    _args_endpoint(p)
    p.add_argument("--requests", type=int, default=8)
    p.add_argument("--concurrency", type=int, default=1)
    p.set_defaults(func=cmd_medir)

    p = sub.add_parser("comparar", help="Testa várias concorrências e recomenda a melhor")
    _args_endpoint(p)
    p.add_argument("--concorrencias", default="1,4,8,16")
    p.add_argument("--requests", type=int, default=0,
                   help="Requisições por configuração (0 = automático: 2x a concorrência)")
    p.add_argument("--objetivo", choices=["velocidade", "custo"], default="custo")
    p.set_defaults(func=cmd_comparar)

    p = sub.add_parser("relatorio", help="Economia em dólar a partir de medições salvas")
    p.add_argument("--antes", required=True, help="JSON da medição antes")
    p.add_argument("--depois", required=True, help="JSON da medição depois")
    p.add_argument("--custo-hora-usd", type=float, required=True,
                   help="Custo do servidor em dólar por hora (informado por você)")
    p.add_argument("--tokens-mes", type=float, required=True,
                   help="Volume de tokens de saída por mês (informado por você)")
    p.add_argument("--taxa-cobranca", type=float, default=TAXA_COBRANCA_PADRAO,
                   help="Percentual da economia cobrado pela Tokvia (padrão: 0.20 = 20%%)")
    p.set_defaults(func=cmd_relatorio)

    p = sub.add_parser("servir", help="Painel local com as medições salvas")
    p.add_argument("--dados", default="tokvia-medicoes.json")
    p.add_argument("--porta", type=int, default=8765)
    p.set_defaults(func=cmd_servir)

    p = sub.add_parser(
        "demo",
        help="1 comando: sobe servidor de TESTE local e roda medir+comparar "
             "(não é modelo de IA real; valida a instalação)")
    p.add_argument("--porta", type=int, default=0,
                   help="Porta do servidor de teste (0 = porta livre automática)")
    p.add_argument("--requests", type=int, default=8)
    p.add_argument("--salvar", default=None,
                   help="Salvar as medições do teste neste JSON (opcional)")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("instalar",
                       help="Verifica Python, arquivos e testes; diz OK/erro")
    p.add_argument("--pasta", default="dados", help="Pasta de dados a criar")
    p.add_argument("--sem-testes", action="store_true",
                   help="Não rodar os testes automatizados")
    p.set_defaults(func=cmd_instalar)

    p = sub.add_parser(
        "aplicar",
        help="Gera aplicar.sh (vLLM/Ollama) com a melhor configuração; "
             "não executa sem --executar + confirmação")
    p.add_argument("--medicoes", default=None,
                   help="JSON de medições do 'comparar' para escolher a melhor")
    p.add_argument("--objetivo", choices=["velocidade", "custo"], default="custo")
    p.add_argument("--model", default=None)
    p.add_argument("--concorrencia", type=int, default=None)
    p.add_argument("--max-model-len", type=int, default=None)
    p.add_argument("--gpu-memory-utilization", type=float, default=None)
    p.add_argument("--quantizacao", default=None,
                   help="Ex.: awq, gptq, fp8 (só entra no comando do vLLM)")
    p.add_argument("--motor", choices=["ambos", "vllm", "ollama"], default="ambos")
    p.add_argument("--porta-vllm", type=int, default=8000)
    p.add_argument("--saida", default="aplicar.sh")
    p.add_argument("--executar", action="store_true",
                   help="Executa o script depois de você digitar APLICAR")
    p.set_defaults(func=cmd_aplicar)

    p = sub.add_parser(
        "qualidade",
        help="Guarda de qualidade: compara respostas antes/depois "
             "(checagem simples de similaridade)")
    p.add_argument("--antes-url", default=None)
    p.add_argument("--depois-url", default=None)
    p.add_argument("--antes-json", default=None)
    p.add_argument("--depois-json", default=None)
    p.add_argument("--model", default=None, help="Modelo (antes e depois)")
    p.add_argument("--antes-model", default=None)
    p.add_argument("--depois-model", default=None)
    p.add_argument("--api-key-env", default=None)
    p.add_argument("--max-tokens", type=int, default=128)
    p.add_argument("--timeout", type=float, default=120.0)
    p.add_argument("--tolerancia", type=float, default=0.20,
                   help="Degradação máxima aceita (padrão: 0.20 = 20%%)")
    p.add_argument("--salvar-antes", default=None,
                   help="Salvar as respostas 'antes' neste JSON")
    p.add_argument("--salvar", default=None, help="Salvar o resultado neste JSON")
    p.set_defaults(func=cmd_qualidade)

    p = sub.add_parser(
        "fatura",
        help="Fatura dos 20%% da economia (Asaas/Mercado Pago/Stripe); "
             "sem chave e sem --enviar é só simulação rotulada")
    p.add_argument("--economia-mensal", type=float, required=True,
                   help="Economia mensal medida, em dólar (ex.: 3000)")
    p.add_argument("--provedor", choices=["asaas", "mercado-pago", "stripe"],
                   default="asaas")
    p.add_argument("--metodo",
                   choices=["pix", "boleto", "cartao", "transferencia"],
                   default="pix",
                   help="Asaas/Mercado Pago: pix, boleto, cartao. "
                        "Stripe: cartao, transferencia")
    p.add_argument("--cliente", default="cliente-exemplo",
                   help="Identificador do cliente no provedor (ex.: id do Asaas)")
    p.add_argument("--cliente-email", default="cliente@exemplo.com")
    p.add_argument("--moeda", default=None,
                   help="Moeda da fatura (padrão: BRL no Brasil, USD no Stripe)")
    p.add_argument("--cambio", type=float, default=None,
                   help="Câmbio US$->moeda da fatura (ex.: 5.40 para real)")
    p.add_argument("--taxa-cobranca", type=float, default=TAXA_COBRANCA_PADRAO,
                   help="Percentual da economia cobrado (padrão: 0.20 = 20%%)")
    p.add_argument("--enviar", action="store_true",
                   help="Envia a cobrança de verdade (exige chave no ambiente "
                        "e digitar COBRAR)")
    p.set_defaults(func=cmd_fatura)

    p = sub.add_parser(
        "catalogo",
        help="Biblioteca de modelos otimizados (listar/importar medição real)")
    p.add_argument("acao", choices=["listar", "importar"])
    p.add_argument("arquivo", nargs="?", default=None,
                   help="resultado.json da medição (só em 'importar')")
    p.add_argument("--busca", default=None, help="Filtrar por texto")
    p.add_argument("--status", choices=["medido", "aguardando_medicao_gpu"],
                   default=None)
    p.add_argument("--catalogo", default=None,
                   help="Caminho do catalogo.json (padrão: dados/catalogo.json)")
    p.set_defaults(func=cmd_catalogo)

    p = sub.add_parser(
        "treinar",
        help="Biblioteca de treinamento: receitas LoRA/QLoRA para o Kaggle")
    p.add_argument("--metodo", choices=["lora", "qlora", "fine-tuning"],
                   default=None)
    p.add_argument("--busca", default=None, help="Filtrar por texto")
    p.set_defaults(func=cmd_treinar)

    p = sub.add_parser(
        "rodar",
        help="Roda modelo no Replicate por API (paga por segundo de GPU; "
             "sem REPLICATE_API_TOKEN não executa nada)")
    p.add_argument("--modelo", required=True,
                   help="Slug no Replicate, ex.: meta/meta-llama-3.1-8b-instruct")
    p.add_argument("--prompt", required=True)
    p.add_argument("--max-tokens", type=int, default=512)
    p.set_defaults(func=cmd_rodar)

    p = sub.add_parser(
        "planos",
        help="Planos Free/PRO/Team/Enterprise, GPU por hora e os 20%% "
             "(pagamento ainda não ativado, nada é cobrado)")
    p.add_argument("--plano", choices=["free", "pro", "team", "enterprise"],
                   default=None, help="Calcular a assinatura deste plano")
    p.add_argument("--pessoas", type=int, default=1,
                   help="Pessoas da equipe (plano por pessoa)")
    p.add_argument("--horas-gpu", type=float, default=None,
                   help="Estimar referência de aluguel de GPU por hora")
    p.set_defaults(func=cmd_planos)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ErroEndpoint, ValueError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
