"""Pagamentos Tokvia: fatura da assinatura e da GPU alugada.

Receita Tokvia: assinaturas Free/PRO/Team/Enterprise + GPU alugada
por hora. Fatura de US$ 0 não é enviada a provedor nenhum.

Provedores preparados (adaptadores que só montam a requisição):
- Asaas: Pix, boleto e cartão no Brasil.
- Mercado Pago: Pix, boleto e cartão no Brasil.
- Stripe: cartão internacional e transferência.

Segurança:
- Chaves SÓ por variável de ambiente (ASAAS_API_KEY,
  MERCADO_PAGO_ACCESS_TOKEN, STRIPE_SECRET_KEY). Nunca são salvas,
  logadas nem aparecem na requisição montada para exibição.
- Sem chave (ou sem confirmação explícita), tudo roda em SIMULAÇÃO
  rotulada: mostra a fatura e o payload, sem enviar nada.
- Enviar de verdade exige chave no ambiente E confirmação digitada
  (a CLI pede a palavra COBRAR). Veja docs/PAGAMENTOS.md.

Só biblioteca padrão do Python 3.10+. Nenhum pip install necessário.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

# provedor -> (variável de ambiente da chave, métodos aceitos, moeda padrão)
PROVEDORES = {
    "asaas": {
        "rotulo": "Asaas (Brasil)",
        "env_chave": "ASAAS_API_KEY",
        "metodos": ("pix", "boleto", "cartao"),
        "moeda_padrao": "BRL",
    },
    "mercado-pago": {
        "rotulo": "Mercado Pago (Brasil)",
        "env_chave": "MERCADO_PAGO_ACCESS_TOKEN",
        "metodos": ("pix", "boleto", "cartao"),
        "moeda_padrao": "BRL",
    },
    "stripe": {
        "rotulo": "Stripe (internacional)",
        "env_chave": "STRIPE_SECRET_KEY",
        "metodos": ("cartao", "transferencia"),
        "moeda_padrao": "USD",
    },
}

METODOS_ROTULO = {
    "pix": "Pix",
    "boleto": "Boleto",
    "cartao": "Cartão",
    "transferencia": "Transferência",
}


def gerar_fatura(valor_usd: float, provedor: str = "asaas",
                 metodo: str = "pix",
                 descricao: str = "Tokvia — assinatura do mês",
                 moeda: str | None = None, cambio: float | None = None,
                 cliente: str = "cliente-exemplo",
                 cliente_email: str = "cliente@exemplo.com",
                 vencimento_dias: int = 7) -> dict:
    """Monta a fatura (assinatura/GPU) a partir do valor em US$.

    Valor zero ou negativo gera fatura de US$ 0 (nada a cobrar).
    """
    if provedor not in PROVEDORES:
        raise ValueError(
            f"Provedor desconhecido: {provedor}. "
            f"Use um de: {', '.join(PROVEDORES)}.")
    info = PROVEDORES[provedor]
    if metodo not in info["metodos"]:
        raise ValueError(
            f"Método '{metodo}' não é aceito pelo {info['rotulo']}. "
            f"Métodos: {', '.join(info['metodos'])}.")
    if cambio is not None and cambio <= 0:
        raise ValueError("câmbio precisa ser maior que zero.")
    cobranca_usd = round(float(valor_usd), 2) if valor_usd > 0 else 0.0
    moeda = (moeda or info["moeda_padrao"]).upper()
    if moeda == "USD":
        valor = cobranca_usd
    elif cambio:
        valor = round(cobranca_usd * cambio, 2)
    else:
        valor = cobranca_usd
    return {
        "descricao": descricao,
        "valor_usd": cobranca_usd,
        "provedor": provedor,
        "provedor_rotulo": info["rotulo"],
        "metodo": metodo,
        "metodo_rotulo": METODOS_ROTULO[metodo],
        "moeda": moeda,
        "valor": valor,
        "cambio_aplicado": cambio if moeda != "USD" else None,
        "conversao_pendente": moeda != "USD" and not cambio and cobranca_usd > 0,
        "cliente": cliente,
        "cliente_email": cliente_email,
        "vencimento": (date.today() + timedelta(days=vencimento_dias)).isoformat(),
        "nada_a_cobrar": cobranca_usd <= 0,
    }


def _payload_asaas(f: dict) -> dict:
    billing = {"pix": "PIX", "boleto": "BOLETO", "cartao": "CREDIT_CARD"}
    return {
        "customer": f["cliente"],
        "billingType": billing[f["metodo"]],
        "value": f["valor"],
        "dueDate": f["vencimento"],
        "description": f["descricao"],
    }


def _payload_mercado_pago(f: dict) -> dict:
    metodo = {"pix": "pix", "boleto": "bolbradesco", "cartao": "visa"}
    return {
        "transaction_amount": f["valor"],
        "description": f["descricao"],
        "payment_method_id": metodo[f["metodo"]],
        "payer": {"email": f["cliente_email"]},
    }


def _payload_stripe(f: dict) -> dict:
    # Checkout Session: o cliente paga na página do Stripe.
    # Transferência usa customer_balance (bank transfer) quando habilitado
    # na conta; cartão usa card. Valores em centavos.
    tipo = "card" if f["metodo"] == "cartao" else "customer_balance"
    return {
        "mode": "payment",
        "payment_method_types[]": tipo,
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": f["moeda"].lower(),
        "line_items[0][price_data][unit_amount]": str(int(round(f["valor"] * 100))),
        "line_items[0][price_data][product_data][name]": f["descricao"],
        "customer_email": f["cliente_email"],
    }


_MONTADORES = {
    "asaas": ("https://api.asaas.com/v3/payments", _payload_asaas, "json"),
    "mercado-pago": ("https://api.mercadopago.com/v1/payments",
                     _payload_mercado_pago, "json"),
    "stripe": ("https://api.stripe.com/v1/checkout/sessions",
               _payload_stripe, "form"),
}


def montar_requisicao(fatura: dict) -> dict:
    """Requisição pronta para exibição — SEM a chave (só o nome da env)."""
    url, montar, formato = _MONTADORES[fatura["provedor"]]
    return {
        "metodo_http": "POST",
        "url": url,
        "formato": formato,
        "cabecalhos": {
            "Content-Type": ("application/json" if formato == "json"
                             else "application/x-www-form-urlencoded"),
            "Autenticação": f"chave da variável {PROVEDORES[fatura['provedor']]['env_chave']} (não exibida)",
        },
        "payload": montar(fatura),
    }


def chave_configurada(provedor: str) -> bool:
    """True se a chave do provedor existe no ambiente (sem revelar o valor)."""
    return bool(os.environ.get(PROVEDORES[provedor]["env_chave"]))


def enviar_fatura(fatura: dict, confirmacao: str) -> dict:
    """Envia a cobrança ao provedor. Exige confirmação digitada e chave.

    Fatura US$ 0 não envia nada. A chave vem só do
    ambiente e nunca é salva nem logada.
    """
    if fatura["nada_a_cobrar"]:
        return {"enviado": False, "simulacao": False,
                "motivo": "Fatura US$ 0: nada a cobrar, nada enviado."}
    if confirmacao != "COBRAR":
        return {"enviado": False, "simulacao": True,
                "motivo": "Confirmação não digitada (COBRAR): nada enviado, só simulação."}
    provedor = fatura["provedor"]
    chave = os.environ.get(PROVEDORES[provedor]["env_chave"])
    if not chave:
        return {"enviado": False, "simulacao": True,
                "motivo": (f"Chave não configurada: defina "
                           f"{PROVEDORES[provedor]['env_chave']} no ambiente. "
                           "Nada enviado, só simulação. Veja docs/PAGAMENTOS.md.")}
    if fatura["conversao_pendente"]:
        return {"enviado": False, "simulacao": True,
                "motivo": ("Fatura em dólar para provedor em real sem câmbio: "
                           "informe --cambio antes de cobrar. Nada enviado.")}
    req = montar_requisicao(fatura)
    if req["formato"] == "json":
        corpo = json.dumps(req["payload"]).encode("utf-8")
        cabecalhos = {"Content-Type": "application/json"}
    else:
        corpo = urllib.parse.urlencode(req["payload"]).encode("utf-8")
        cabecalhos = {"Content-Type": "application/x-www-form-urlencoded"}
    if provedor == "asaas":
        cabecalhos["access_token"] = chave
    else:
        cabecalhos["Authorization"] = f"Bearer {chave}"
    pedido = urllib.request.Request(req["url"], data=corpo,
                                    headers=cabecalhos, method="POST")
    try:
        with urllib.request.urlopen(pedido, timeout=30) as resp:
            dados = json.loads(resp.read().decode("utf-8", "replace") or "{}")
            return {"enviado": True, "simulacao": False,
                    "status_http": resp.status,
                    "id_provedor": dados.get("id"),
                    "url_pagamento": (dados.get("invoiceUrl")
                                      or dados.get("url")
                                      or dados.get("ticket_url"))}
    except urllib.error.HTTPError as exc:
        detalhe = exc.read().decode("utf-8", "replace")[:500]
        return {"enviado": False, "simulacao": False,
                "motivo": f"Provedor recusou (HTTP {exc.code}): {detalhe}"}
    except (urllib.error.URLError, TimeoutError) as exc:
        return {"enviado": False, "simulacao": False,
                "motivo": f"Falha de rede ao falar com o provedor: {exc}"}
