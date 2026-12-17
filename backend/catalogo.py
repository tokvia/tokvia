"""Catálogo Tokvia de modelos otimizados.

Regra de ouro: número só entra se foi medido. Modelo sem medição fica
com status "aguardando_medicao_gpu" e campos de medição nulos — nada
é inventado. Custo por 1M tokens só é calculado quando há tok/s medido
E custo de GPU por hora informado na medição.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CAMINHO_PADRAO = RAIZ / "dados" / "catalogo.json"

STATUS_MEDIDO = "medido"
STATUS_AGUARDANDO = "aguardando_medicao_gpu"
FONTES = {"kaggle", "replicate", "local"}


def custo_por_1m_tokens(tok_s: float | None,
                        custo_hora_usd: float | None) -> float | None:
    """US$ por 1M tokens de saída, a partir de tok/s medido e custo/hora.

    Sem tok/s medido ou sem custo informado: None (não inventa).
    """
    if not tok_s or tok_s <= 0 or custo_hora_usd is None or custo_hora_usd < 0:
        return None
    return round(custo_hora_usd / (tok_s * 3600) * 1_000_000, 4)


def carregar(caminho: str | Path = CAMINHO_PADRAO) -> dict:
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    if not isinstance(dados, dict) or not isinstance(dados.get("modelos"), list):
        raise ValueError("Catálogo inválido: esperado objeto com lista 'modelos'.")
    return dados


def salvar(catalogo: dict, caminho: str | Path = CAMINHO_PADRAO) -> None:
    catalogo["atualizado_em"] = datetime.now(timezone.utc).isoformat()
    Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    Path(caminho).write_text(
        json.dumps(catalogo, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")


def _validar_medicao(resultado: dict) -> None:
    if not isinstance(resultado, dict):
        raise ValueError("Resultado de medição deve ser um objeto JSON.")
    if not str(resultado.get("modelo") or "").strip():
        raise ValueError("Resultado sem 'modelo'.")
    tok_s = resultado.get("tok_s")
    if not isinstance(tok_s, (int, float)) or tok_s <= 0:
        raise ValueError("Resultado sem 'tok_s' medido maior que zero. "
                         "Sem medição real, nada entra no catálogo.")
    fonte = str(resultado.get("fonte") or "").strip().lower()
    if fonte not in FONTES:
        raise ValueError(f"'fonte' deve ser uma de {sorted(FONTES)} "
                         f"(recebido: {fonte!r}).")


def importar_resultado(catalogo: dict, resultado: dict) -> dict:
    """Importa uma medição real (Kaggle/Replicate/local) para o catálogo.

    Atualiza o modelo se já existir; cria entrada nova se não existir.
    Devolve a entrada atualizada.
    """
    _validar_medicao(resultado)
    slug = str(resultado.get("slug") or resultado["modelo"]).strip()
    entrada = next((m for m in catalogo["modelos"]
                    if m.get("slug") == slug
                    or m.get("modelo") == resultado["modelo"]), None)
    if entrada is None:
        entrada = {
            "slug": slug,
            "modelo": resultado["modelo"],
            "licenca": resultado.get("licenca"),
            "tamanho": resultado.get("tamanho"),
            "replicate_slug": resultado.get("replicate_slug"),
        }
        catalogo["modelos"].append(entrada)
    custo_hora = resultado.get("custo_hora_usd")
    entrada.update({
        "status": STATUS_MEDIDO,
        "tok_s_medido": float(resultado["tok_s"]),
        "latencia_media_s": resultado.get("latencia_media_s"),
        "custo_hora_usd": custo_hora,
        "custo_1m_tokens_usd": custo_por_1m_tokens(
            float(resultado["tok_s"]), custo_hora),
        "melhor_configuracao": resultado.get("melhor_configuracao"),
        "fonte_medicao": str(resultado["fonte"]).lower(),
        "hardware": resultado.get("hardware"),
        "medido_em": resultado.get("medido_em")
        or datetime.now(timezone.utc).date().isoformat(),
        "nota": resultado.get("nota"),
    })
    for campo in ("licenca", "tamanho", "replicate_slug"):
        if resultado.get(campo):
            entrada[campo] = resultado[campo]
    return entrada


def ranking_por_custo(catalogo: dict) -> list[dict]:
    """Modelos medidos com custo calculado, do mais barato ao mais caro."""
    medidos = [m for m in catalogo["modelos"]
               if m.get("status") == STATUS_MEDIDO
               and m.get("custo_1m_tokens_usd") is not None]
    return sorted(medidos, key=lambda m: m["custo_1m_tokens_usd"])


def buscar(catalogo: dict, termo: str = "", status: str | None = None) -> list[dict]:
    termo = (termo or "").strip().lower()
    saida = []
    for m in catalogo["modelos"]:
        if status and m.get("status") != status:
            continue
        if termo and termo not in json.dumps(m, ensure_ascii=False).lower():
            continue
        saida.append(m)
    return saida


def resumo(catalogo: dict) -> dict:
    modelos = catalogo["modelos"]
    return {
        "total": len(modelos),
        "medidos": sum(1 for m in modelos if m.get("status") == STATUS_MEDIDO),
        "aguardando_medicao_gpu": sum(
            1 for m in modelos if m.get("status") == STATUS_AGUARDANDO),
        "ranking_custo": [m["slug"] for m in ranking_por_custo(catalogo)],
    }
