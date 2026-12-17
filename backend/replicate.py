"""Adaptador Replicate da Tokvia: rodar modelo por API, pagando por segundo.

A chave vem só da variável de ambiente REPLICATE_API_TOKEN. Ela nunca é
salva, logada ou exibida. Sem chave, nada é executado e nada é fingido:
o CLI explica como ativar.

Custo: o Replicate cobra por segundo de GPU do modelo escolhido. Esse
custo é repasse — a receita da Tokvia é assinatura + GPU alugada,
não margem sobre a economia do cliente. Confira o preço por segundo na página do
modelo antes de rodar.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

ENV_CHAVE = "REPLICATE_API_TOKEN"
URL_API = "https://api.replicate.com/v1/predictions"


def chave_configurada() -> bool:
    return bool(os.environ.get(ENV_CHAVE))


def montar_payload(modelo_slug: str, prompt: str,
                   max_tokens: int = 512) -> dict:
    """Payload da API do Replicate para um modelo oficial (owner/nome)."""
    if "/" not in modelo_slug:
        raise ValueError(
            "Modelo do Replicate precisa ser 'dono/nome', "
            "ex.: meta/meta-llama-3.1-8b-instruct.")
    if not prompt.strip():
        raise ValueError("Prompt vazio.")
    return {
        "model": modelo_slug,
        "input": {"prompt": prompt, "max_tokens": max_tokens},
    }


def _requisicao(url: str, chave: str, payload: dict | None = None,
                timeout: float = 60.0) -> dict:
    dados = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=dados,
        headers={"Authorization": f"Bearer {chave}",
                 "Content-Type": "application/json"},
        method="POST" if dados is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def rodar(modelo_slug: str, prompt: str, max_tokens: int = 512,
          timeout_total_s: float = 300.0, intervalo_s: float = 2.0,
          _requisicao_fn=None, _dormir=time.sleep) -> dict:
    """Executa de verdade no Replicate. Sem chave: não executa nada."""
    if not chave_configurada():
        return {
            "executado": False,
            "motivo": (f"{ENV_CHAVE} não definida no ambiente. "
                       "Crie a conta no Replicate, pegue o token e rode: "
                       f"export {ENV_CHAVE}=seu-token (nunca cole o token "
                       "em chat nem no código)."),
        }
    chave = os.environ[ENV_CHAVE]
    requisicao = _requisicao_fn or _requisicao
    payload = montar_payload(modelo_slug, prompt, max_tokens)
    inicio = time.perf_counter()
    try:
        predicao = requisicao(URL_API, chave, payload)
        url_status = (predicao.get("urls") or {}).get("get")
        while predicao.get("status") in ("starting", "processing"):
            if time.perf_counter() - inicio > timeout_total_s:
                return {"executado": True, "status": "timeout",
                        "id": predicao.get("id"),
                        "motivo": "Tempo esgotado esperando o Replicate."}
            _dormir(intervalo_s)
            if not url_status:
                break
            predicao = requisicao(url_status, chave)
    except urllib.error.HTTPError as exc:
        return {"executado": True, "status": "erro",
                "motivo": f"Replicate respondeu HTTP {exc.code}."}
    except urllib.error.URLError as exc:
        return {"executado": True, "status": "erro",
                "motivo": f"Falha de rede ao falar com o Replicate: {exc.reason}"}
    saida = predicao.get("output")
    if isinstance(saida, list):
        saida = "".join(str(parte) for parte in saida)
    return {
        "executado": True,
        "status": predicao.get("status"),
        "id": predicao.get("id"),
        "modelo": modelo_slug,
        "saida": saida,
        "erro": predicao.get("error"),
        "tempo_s": round(time.perf_counter() - inicio, 2),
        "nota_custo": ("O Replicate cobra por segundo de GPU deste modelo "
                       "(repasse). Confira o preço na página do modelo."),
    }
