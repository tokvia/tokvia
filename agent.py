#!/usr/bin/env python3
"""Agente Tokvia: testa configurações reais e escolhe a melhor.

O agente roda medições de verdade contra o endpoint informado, variando a
configuração de requisição (concorrência), escolhe a melhor pelo objetivo
(custo = maior tok/s total; velocidade = menor latência média), registra a
aplicação no banco SQLite e calcula a economia projetada em dólar quando o
usuário informa custo/hora e volume mensal.

Limite honesto: o agente NÃO reinicia nem reconfigura o servidor do cliente.
Mudar precisão/quantização/batch dentro do motor (vLLM, llama.cpp etc.)
exige acesso ao servidor. Aqui, "aplicar" significa: medir, escolher a
melhor configuração de requisição e registrar a decisão com antes/depois.
Com --gerar-aplicar, ele também gera o aplicar.sh (vLLM/Ollama) com os
parâmetros recomendados — sem executar nada; quem roda é o usuário.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import tokvia  # noqa: E402
from backend import db  # noqa: E402

CONCORRENCIAS_PADRAO = (1, 4, 8, 16)


def aplicar_melhor_configuracao(
    url: str,
    model: str,
    api_key: str | None = None,
    objetivo: str = "custo",
    concorrencias: tuple[int, ...] | list[int] = CONCORRENCIAS_PADRAO,
    requests_por_config: int = 0,
    max_tokens: int = 128,
    prompt: str = tokvia.PROMPT_PADRAO,
    timeout: float = 120.0,
    stream: bool = False,
    custo_hora_usd: float | None = None,
    taxa_cobranca: float = tokvia.TAXA_COBRANCA_PADRAO,
    tokens_mes: float | None = None,
    db_path: str | Path | None = None,
) -> dict:
    """Testa cada concorrência de verdade e devolve o resultado completo.

    Levanta tokvia.ErroEndpoint se nenhuma configuração funcionar.
    Se db_path for informado, salva cada medição e a aplicação no SQLite.
    """
    if objetivo not in ("custo", "velocidade"):
        raise ValueError("objetivo deve ser 'custo' ou 'velocidade'.")

    resultados: list[dict] = []
    falhas_config: list[dict] = []
    for conc in concorrencias:
        pedidos = requests_por_config or max(int(conc) * 2, 4)
        try:
            medicao = tokvia.medir(
                url, model, api_key, pedidos, int(conc), max_tokens, prompt,
                timeout=timeout, stream=stream,
            )
        except tokvia.ErroEndpoint as exc:
            falhas_config.append({"concurrency": int(conc), "erro": str(exc)})
            continue
        medicao["concorrencia_testada"] = int(conc)
        if db_path is not None:
            medicao["id"] = db.salvar_medicao(
                db_path, medicao, origem="agente", objetivo=objetivo)
        resultados.append(medicao)

    if not resultados:
        primeiro = falhas_config[0]["erro"] if falhas_config else "desconhecido"
        raise tokvia.ErroEndpoint(
            "Nenhuma configuração funcionou. Primeiro erro: " + primeiro
            + "\nConfira se o servidor está rodando, a URL e o nome do modelo."
        )

    melhor = tokvia.escolher_melhor(resultados, objetivo)
    # "Antes" = configuração base (menor concorrência testada que funcionou).
    antes = min(resultados, key=lambda r: r["concorrencia_testada"])

    economia = None
    if (melhor and custo_hora_usd is not None and tokens_mes
            and antes.get("tok_s_total") and melhor.get("tok_s_total")):
        economia = tokvia.calcular_economia(
            antes["tok_s_total"], melhor["tok_s_total"],
            float(custo_hora_usd), float(tokens_mes),
            taxa_cobranca=taxa_cobranca,
        )
        economia["rotulo"] = ("projeção sobre tok/s medidos e custo/volume "
                              "informados pelo usuário")

    aplicacao = {
        "quando": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "url": tokvia.normalizar_url(url),
        "model": model,
        "objetivo": objetivo,
        "config_escolhida": (
            {"concurrency": melhor["concorrencia_testada"],
             "max_tokens": max_tokens,
             "tok_s_total": melhor.get("tok_s_total"),
             "latencia_media_s": (melhor.get("latencia") or {}).get("media_s")}
            if melhor else {}
        ),
        "antes": _resumo(antes),
        "depois": _resumo(melhor) if melhor else None,
        "economia": economia,
        "resultados": resultados,
        "falhas_config": falhas_config,
        "nota": ("O agente mediu e escolheu a melhor configuração de requisição. "
                 "Ele não reinicia nem reconfigura o servidor do cliente."),
    }
    if db_path is not None:
        aplicacao["id"] = db.salvar_aplicacao(db_path, aplicacao)
    return aplicacao


def _resumo(medicao: dict | None) -> dict | None:
    if not medicao:
        return None
    return {
        "id": medicao.get("id"),
        "concurrency": medicao.get("concorrencia_testada"),
        "tok_s_total": medicao.get("tok_s_total"),
        "latencia_media_s": (medicao.get("latencia") or {}).get("media_s"),
        "latencia_p95_s": (medicao.get("latencia") or {}).get("p95_s"),
        "ttft_medio_s": medicao.get("ttft_medio_s"),
        "ok": medicao.get("ok"),
        "falhas": medicao.get("falhas"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent",
        description="Agente Tokvia: testa configurações reais e escolhe a melhor.")
    parser.add_argument("--url", required=True,
                        help="Ex.: http://localhost:11434/v1 (Ollama)")
    parser.add_argument("--model", required=True)
    parser.add_argument("--api-key-env", default="TOKVIA_API_KEY",
                        help="Variável de ambiente com a chave (se o endpoint exigir)")
    parser.add_argument("--objetivo", choices=["custo", "velocidade"], default="custo")
    parser.add_argument("--concorrencias", default="1,4,8,16")
    parser.add_argument("--max-tokens", type=int, default=128)
    parser.add_argument("--custo-hora-usd", type=float, default=None)
    parser.add_argument("--tokens-mes", type=float, default=None)
    parser.add_argument("--taxa-cobranca", type=float, default=tokvia.TAXA_COBRANCA_PADRAO,
                        help="Percentual da economia cobrado pela Tokvia (padrão: 0.20)")
    parser.add_argument("--db", default="tokvia.db")
    parser.add_argument("--gerar-aplicar", default=None, metavar="ARQUIVO",
                        help="Gera o script de lançamento (ex.: aplicar.sh) "
                             "com a configuração escolhida; não executa")
    parser.add_argument("--max-model-len", type=int, default=None)
    parser.add_argument("--gpu-memory-utilization", type=float, default=None)
    parser.add_argument("--quantizacao", default=None)
    args = parser.parse_args(argv)

    try:
        aplicacao = aplicar_melhor_configuracao(
            url=args.url,
            model=args.model,
            api_key=os.environ.get(args.api_key_env) or None,
            objetivo=args.objetivo,
            concorrencias=[int(c) for c in args.concorrencias.split(",") if c.strip()],
            max_tokens=args.max_tokens,
            custo_hora_usd=args.custo_hora_usd,
            tokens_mes=args.tokens_mes,
            taxa_cobranca=args.taxa_cobranca,
            db_path=args.db,
        )
    except tokvia.ErroEndpoint as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(
        {k: aplicacao[k] for k in
         ("quando", "model", "objetivo", "config_escolhida", "antes",
          "depois", "economia", "nota")},
        ensure_ascii=False, indent=2))
    print(f"Aplicação registrada em {args.db}")
    if args.gerar_aplicar:
        escolhida = aplicacao.get("config_escolhida") or {}
        tokvia.salvar_script_aplicar(
            args.gerar_aplicar, model=args.model,
            concorrencia=int(escolhida.get("concurrency") or 1),
            max_model_len=args.max_model_len,
            gpu_memory_utilization=args.gpu_memory_utilization,
            quantizacao=args.quantizacao)
        print(f"Script de lançamento salvo em {args.gerar_aplicar} "
              "(não foi executado). Para aplicar no seu servidor:")
        comando = (args.gerar_aplicar if "/" in args.gerar_aplicar
                   else f"./{args.gerar_aplicar}")
        print(f"  {comando} vllm     # ou: {comando} ollama")
    return 0


if __name__ == "__main__":
    sys.exit(main())
