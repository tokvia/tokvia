"""Planos Tokvia: modelo de negócio da biblioteca de eficiência.

Cópia do modelo que funciona no mercado de bibliotecas de modelos:
biblioteca pública grátis atrai todo mundo; quem precisa de modelo
privado e segurança paga assinatura (PRO, Team, Enterprise); rodar
modelo paga GPU por hora/segundo (repasse, sem GPU própria). O
diferencial Tokvia: cada modelo com etiqueta de custo medido.
Economia antes/depois é informação para o cliente.

Honestidade: pagamento ainda NÃO ativado. Este módulo só guarda a
tabela e faz a conta da assinatura. Nada aqui cobra ninguém.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CAMINHO_PADRAO = RAIZ / "dados" / "planos.json"
SLUGS = ("free", "pro", "team", "enterprise")


def carregar(caminho: str | Path = CAMINHO_PADRAO) -> dict:
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    if not isinstance(dados, dict) or not isinstance(dados.get("planos"), list):
        raise ValueError("planos.json inválido: esperado objeto com lista 'planos'.")
    slugs = [p.get("slug") for p in dados["planos"]]
    if slugs != list(SLUGS):
        raise ValueError(f"planos.json inválido: planos esperados {list(SLUGS)}, "
                         f"recebidos {slugs}.")
    return dados


def buscar(dados: dict, slug: str) -> dict:
    slug = (slug or "").strip().lower()
    for plano in dados["planos"]:
        if plano["slug"] == slug:
            return plano
    raise ValueError(f"Plano desconhecido: {slug!r}. "
                     f"Planos: {', '.join(SLUGS)}.")


def calcular_assinatura(dados: dict, slug: str, pessoas: int = 1) -> dict:
    """Conta simples da assinatura mensal. Não cobra nada.

    Enterprise é sob consulta: devolve total None, sem inventar preço.
    """
    if not isinstance(pessoas, int) or pessoas < 1:
        raise ValueError("Informe pelo menos 1 pessoa.")
    plano = buscar(dados, slug)
    preco = plano.get("preco_mensal_usd")
    if preco is None:
        return {
            "plano": plano["slug"],
            "nome": plano["nome"],
            "pessoas": pessoas,
            "preco_mensal_usd": None,
            "total_mensal_usd": None,
            "rotulo": "Sob consulta: preço fechado em contrato, "
                      "não inventamos número aqui.",
            "pagamento_ativado": bool(dados.get("pagamento_ativado")),
            "cobra_agora": False,
        }
    total = preco * pessoas if plano.get("por_pessoa") else preco
    return {
        "plano": plano["slug"],
        "nome": plano["nome"],
        "pessoas": pessoas,
        "preco_mensal_usd": preco,
        "por_pessoa": bool(plano.get("por_pessoa")),
        "total_mensal_usd": round(total, 2),
        "rotulo": (f"{plano['nome']}: US$ {preco:.2f}"
                   + (f" x {pessoas} pessoa(s)" if plano.get("por_pessoa") else "")
                   + f" = US$ {total:.2f}/mês"),
        "pagamento_ativado": bool(dados.get("pagamento_ativado")),
        "cobra_agora": False,
    }


def estimar_gpu(dados: dict, horas: float) -> dict:
    """Estimativa de referência do aluguel de GPU. Não é cobrança.

    Usa o piso da tabela (a partir de US$ 0,50/hora). O preço real é o
    do provedor (Replicate, por segundo, repasse) ou zero no Kaggle,
    dentro da cota.
    """
    if horas is None or horas < 0:
        raise ValueError("Informe horas de GPU maior ou igual a zero.")
    piso = dados["gpu_por_hora"]["a_partir_de_usd_hora"]
    return {
        "horas": horas,
        "a_partir_de_usd_hora": piso,
        "estimativa_minima_usd": round(horas * piso, 2),
        "rotulo": (f"{horas:g}h de GPU a partir de US$ {piso:.2f}/hora "
                   f"= a partir de US$ {horas * piso:.2f} "
                   "(referência; preço real é o do provedor, repasse)"),
        "cobra_agora": False,
    }
