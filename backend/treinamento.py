"""Biblioteca de treinamento Tokvia: receitas e conjuntos de dados.

Receita é configuração pronta (LoRA/QLoRA/fine-tuning) para rodar no
Kaggle. Nenhuma receita promete resultado: tempo, memória e qualidade
dependem do modelo, dos dados e da GPU — e só entram no catálogo
depois de treino e medição reais.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CAMINHO_PADRAO = RAIZ / "dados" / "treinamento.json"
METODOS = {"lora", "qlora", "fine-tuning"}


def carregar(caminho: str | Path = CAMINHO_PADRAO) -> dict:
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    if not isinstance(dados, dict) \
            or not isinstance(dados.get("receitas"), list) \
            or not isinstance(dados.get("conjuntos_dados"), list):
        raise ValueError("treinamento.json inválido: esperado 'receitas' "
                         "e 'conjuntos_dados'.")
    return dados


def buscar_receitas(dados: dict, metodo: str | None = None,
                    termo: str = "") -> list[dict]:
    if metodo and metodo.lower() not in METODOS:
        raise ValueError(f"Método deve ser um de {sorted(METODOS)}.")
    termo = (termo or "").strip().lower()
    saida = []
    for r in dados["receitas"]:
        if metodo and r.get("metodo") != metodo.lower():
            continue
        if termo and termo not in json.dumps(r, ensure_ascii=False).lower():
            continue
        saida.append(r)
    return saida


def comando_kaggle(receita: dict, dataset: str = "dados.jsonl") -> str:
    """Comando pronto para colar no notebook do Kaggle."""
    return ("python tokvia_kaggle.py --treinar "
            f"--modelo-base {receita['modelo_base']} "
            f"--dataset {dataset} "
            f"--saida-modelo {receita['slug']}-treinado "
            f"--epocas {receita.get('epocas', 1)} "
            f"--lr {receita.get('learning_rate', 0.0002)}")
