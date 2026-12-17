"""Para quem é a Tokvia: mapa público -> plano -> gancho.

Estratégia simples: a biblioteca pública grátis atrai desenvolvedores,
laboratórios e universidades; startups, empresas e enterprise pagam
modelo privado, segurança e economia provada (assinatura +
GPU alugada). Pagamento ainda não ativado: isto é só o mapa, não cobra
ninguém.
"""

from __future__ import annotations

import json
from pathlib import Path

from backend import planos as modulo_planos

RAIZ = Path(__file__).resolve().parent.parent
CAMINHO_PADRAO = RAIZ / "dados" / "publico.json"
SLUGS = ("desenvolvedores", "startups", "empresas", "enterprise",
         "laboratorios", "universidades")


def carregar(caminho: str | Path = CAMINHO_PADRAO) -> dict:
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    if not isinstance(dados, dict) or not isinstance(dados.get("publicos"), list):
        raise ValueError("publico.json inválido: esperado objeto com lista 'publicos'.")
    slugs = [p.get("slug") for p in dados["publicos"]]
    if slugs != list(SLUGS):
        raise ValueError(f"publico.json inválido: públicos esperados {list(SLUGS)}, "
                         f"recebidos {slugs}.")
    tabela = modulo_planos.carregar()
    for publico in dados["publicos"]:
        # O plano indicado precisa existir na tabela de planos.
        modulo_planos.buscar(tabela, publico.get("plano", ""))
        if not publico.get("gancho") or not publico.get("plano_rotulo"):
            raise ValueError(f"publico.json inválido: {publico.get('slug')} "
                             "sem gancho ou plano_rotulo.")
    return dados


def buscar(dados: dict, slug: str) -> dict:
    slug = (slug or "").strip().lower()
    for publico in dados["publicos"]:
        if publico["slug"] == slug:
            return publico
    raise ValueError(f"Público desconhecido: {slug!r}. "
                     f"Públicos: {', '.join(SLUGS)}.")
