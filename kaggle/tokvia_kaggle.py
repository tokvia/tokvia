#!/usr/bin/env python3
"""Tokvia no Kaggle: medir (e treinar) modelo na GPU grátis.

Uso no Kaggle (notebook com GPU ligada):
    !python tokvia_kaggle.py --modelo qwen2.5:7b --slug qwen2.5-7b
    !python tokvia_kaggle.py --treinar --modelo-base Qwen/Qwen2.5-0.5B \
        --dataset dados.jsonl --saida-modelo tokvia-meu-modelo

O que faz:
- Detecta a GPU (nvidia-smi e, se houver, torch).
- Medição: sobe o Ollama se o binário existir; senão usa transformers
  (se instalado) gerando texto e cronometrando tokens reais.
- Treino (--treinar): fine-tuning LoRA com transformers/peft/trl SE
  estiverem instalados no ambiente; sem eles, para com erro claro e
  não finge treino nenhum.
- Exporta resultado.json no formato que o catálogo importa:
    python3 tokvia.py catalogo importar resultado.json

Limites honestos do Kaggle: cota semanal de GPU, sessão com tempo
máximo, disco e RAM limitados. Serve para medir e treinar modelo
pequeno/médio (LoRA/QLoRA). Não serve para atender cliente em produção
nem para treinar modelo grande do zero.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PROMPT_PADRAO = "Explique em duas frases o que é inferência de IA."


def detectar_gpu() -> dict:
    """GPU real via nvidia-smi; torch só confirma, se existir."""
    info = {"gpu": None, "fonte": None}
    if shutil.which("nvidia-smi"):
        try:
            saida = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total",
                 "--format=csv,noheader"],
                capture_output=True, text=True, timeout=30, check=True)
            linhas = [l.strip() for l in saida.stdout.splitlines() if l.strip()]
            if linhas:
                info = {"gpu": linhas[0], "fonte": "nvidia-smi"}
        except (subprocess.SubprocessError, OSError):
            pass
    if not info["gpu"]:
        try:
            import torch  # type: ignore
            if torch.cuda.is_available():
                info = {"gpu": torch.cuda.get_device_name(0), "fonte": "torch"}
        except Exception:
            pass
    return info


def medir_ollama(modelo: str, url: str, requests: int, max_tokens: int) -> dict:
    """Mede endpoint Ollama/OpenAI-compatível já rodando."""
    latencias, tokens = [], 0
    inicio_total = time.perf_counter()
    for _ in range(requests):
        corpo = json.dumps({
            "model": modelo,
            "messages": [{"role": "user", "content": PROMPT_PADRAO}],
            "max_tokens": max_tokens, "temperature": 0,
        }).encode("utf-8")
        req = urllib.request.Request(
            url.rstrip("/") + "/v1/chat/completions", data=corpo,
            headers={"Content-Type": "application/json"}, method="POST")
        inicio = time.perf_counter()
        with urllib.request.urlopen(req, timeout=300) as resp:
            dados = json.loads(resp.read().decode("utf-8"))
        latencias.append(time.perf_counter() - inicio)
        usage = dados.get("usage") or {}
        tokens += int(usage.get("completion_tokens") or 0)
    tempo = time.perf_counter() - inicio_total
    if not tokens:
        raise RuntimeError("Endpoint não devolveu usage.completion_tokens; "
                           "sem token real contado, medição cancelada.")
    return {"tok_s": round(tokens / tempo, 2),
            "latencia_media_s": round(sum(latencias) / len(latencias), 4),
            "tokens_saida": tokens, "requests": requests}


def medir_transformers(modelo_hf: str, max_tokens: int) -> dict:
    """Mede geração real com transformers, se instalado."""
    try:
        import torch  # type: ignore
        from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Nem Ollama rodando nem transformers instalado neste ambiente. "
            "No Kaggle, instale com: pip install transformers accelerate "
            "(e torch já vem no ambiente padrão).") from exc
    dispositivo = "cuda" if torch.cuda.is_available() else "cpu"
    tokenizer = AutoTokenizer.from_pretrained(modelo_hf)
    modelo = AutoModelForCausalLM.from_pretrained(
        modelo_hf, torch_dtype="auto").to(dispositivo)
    entradas = tokenizer(PROMPT_PADRAO, return_tensors="pt").to(dispositivo)
    inicio = time.perf_counter()
    with torch.no_grad():
        saida = modelo.generate(**entradas, max_new_tokens=max_tokens,
                                do_sample=False)
    tempo = time.perf_counter() - inicio
    tokens = int(saida.shape[-1] - entradas["input_ids"].shape[-1])
    if tokens <= 0:
        raise RuntimeError("Geração não produziu tokens; medição cancelada.")
    return {"tok_s": round(tokens / tempo, 2),
            "latencia_media_s": round(tempo, 4),
            "tokens_saida": tokens, "requests": 1,
            "dispositivo": dispositivo}


def treinar_lora(modelo_base: str, dataset_jsonl: str, saida: str,
                 epocas: float, lr: float) -> dict:
    """Fine-tuning LoRA real, só se a pilha estiver instalada."""
    try:
        import torch  # type: ignore  # noqa: F401
        from datasets import load_dataset  # type: ignore
        from peft import LoraConfig, get_peft_model  # type: ignore
        from transformers import (AutoModelForCausalLM, AutoTokenizer,  # type: ignore
                                  Trainer, TrainingArguments)
    except ImportError as exc:
        raise RuntimeError(
            "Pilha de treino não instalada. No Kaggle rode: "
            "pip install transformers peft trl datasets accelerate. "
            "Sem isso, nenhum treino é fingido.") from exc
    if not Path(dataset_jsonl).exists():
        raise RuntimeError(f"Dataset não encontrado: {dataset_jsonl} "
                           "(JSONL com campos 'prompt' e 'resposta').")
    tokenizer = AutoTokenizer.from_pretrained(modelo_base)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    dados = load_dataset("json", data_files=dataset_jsonl, split="train")

    def tokenizar(lote):
        textos = [f"{p}\n{r}" for p, r in zip(lote["prompt"], lote["resposta"])]
        enc = tokenizer(textos, truncation=True, max_length=512,
                        padding="max_length")
        enc["labels"] = [list(ids) for ids in enc["input_ids"]]
        return enc

    dados = dados.map(tokenizar, batched=True,
                      remove_columns=dados.column_names)
    modelo = AutoModelForCausalLM.from_pretrained(modelo_base, torch_dtype="auto")
    modelo = get_peft_model(modelo, LoraConfig(
        r=8, lora_alpha=16, lora_dropout=0.05, task_type="CAUSAL_LM"))
    inicio = time.perf_counter()
    Trainer(model=modelo, train_dataset=dados, args=TrainingArguments(
        output_dir=saida, num_train_epochs=epocas, learning_rate=lr,
        per_device_train_batch_size=2, logging_steps=10,
        save_strategy="no", report_to=[])).train()
    modelo.save_pretrained(saida)
    tokenizer.save_pretrained(saida)
    return {"modelo_treinado": saida, "exemplos": len(dados),
            "tempo_treino_s": round(time.perf_counter() - inicio, 1),
            "metodo": "LoRA"}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Tokvia no Kaggle: medir/treinar em GPU")
    p.add_argument("--modelo", default="qwen2.5:7b",
                   help="Modelo no Ollama (ex.: qwen2.5:7b) ou id do modelo")
    p.add_argument("--slug", default=None, help="Slug no catálogo Tokvia")
    p.add_argument("--url-ollama", default="http://localhost:11434")
    p.add_argument("--requests", type=int, default=8)
    p.add_argument("--max-tokens", type=int, default=128)
    p.add_argument("--custo-hora-usd", type=float, default=None,
                   help="Custo da GPU em US$/hora para estimar custo/1M tokens "
                        "(Kaggle é grátis: deixe vazio ou informe o custo da "
                        "GPU equivalente que você quer comparar)")
    p.add_argument("--saida", default="resultado.json")
    p.add_argument("--treinar", action="store_true",
                   help="Treina LoRA antes de medir")
    p.add_argument("--modelo-base", default=None,
                   help="Modelo base para o treino (ex.: Qwen/Qwen2.5-0.5B)")
    p.add_argument("--dataset", default=None, help="JSONL prompt/resposta")
    p.add_argument("--saida-modelo", default="tokvia-modelo-treinado")
    p.add_argument("--epocas", type=float, default=1.0)
    p.add_argument("--lr", type=float, default=2e-4)
    args = p.parse_args(argv)

    gpu = detectar_gpu()
    print(f"GPU detectada: {gpu['gpu'] or 'nenhuma'}"
          + (f" (via {gpu['fonte']})" if gpu["fonte"] else
             " — medição será em CPU e rotulada assim"))
    resultado = {
        "modelo": args.modelo,
        "slug": args.slug or args.modelo.replace(":", "-").replace("/", "-"),
        "fonte": "kaggle",
        "hardware": gpu["gpu"] or "CPU (sem GPU detectada)",
        "medido_em": datetime.now(timezone.utc).date().isoformat(),
        "custo_hora_usd": args.custo_hora_usd,
    }
    try:
        if args.treinar:
            if not args.modelo_base or not args.dataset:
                print("Erro: --treinar exige --modelo-base e --dataset.",
                      file=sys.stderr)
                return 2
            treino = treinar_lora(args.modelo_base, args.dataset,
                                  args.saida_modelo, args.epocas, args.lr)
            resultado["treino"] = treino
            print(f"Treino LoRA concluído: {treino}")
            args.modelo = args.saida_modelo
            resultado["modelo"] = args.saida_modelo
            resultado["nota"] = ("Modelo treinado via LoRA no Kaggle; "
                                 "medição feita logo após o treino.")
        try:
            medicao = medir_ollama(args.modelo, args.url_ollama,
                                   args.requests, args.max_tokens)
            motor = "Ollama"
        except Exception:
            medicao = medir_transformers(args.modelo, args.max_tokens)
            motor = "transformers"
    except RuntimeError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2
    resultado.update(medicao)
    resultado["melhor_configuracao"] = {"motor": motor, "concorrencia": 1}
    Path(args.saida).write_text(
        json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Medição real: {medicao['tok_s']} tok/s, "
          f"latência média {medicao['latencia_media_s']}s ({motor})")
    print(f"Resultado salvo em {args.saida}. Importe no catálogo com:")
    print(f"  python3 tokvia.py catalogo importar {args.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
