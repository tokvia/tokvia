"use strict";
/* Painel Tokvia: só mostra números de medições reais salvas via API.
   Sem medição no banco = estado vazio honesto. Nada é simulado aqui. */

const estado = { medicoes: [], aplicacoes: [], aba: "performance" };
const $ = (id) => document.getElementById(id);

function esc(v) {
  return String(v ?? "—").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmt(v, sufixo = "") {
  return v === null || v === undefined ? "—" : `${v}${sufixo}`;
}
function mensagem(texto, ok = false) {
  const el = $("mensagem");
  el.hidden = !texto;
  el.textContent = texto || "";
  el.className = "mensagem" + (ok ? " ok" : "");
}

async function api(rota, opcoes) {
  const resp = await fetch(rota, opcoes);
  const dados = await resp.json().catch(() => ({}));
  if (!resp.ok || dados.ok === false) {
    throw new Error(dados.erro || `Erro HTTP ${resp.status}`);
  }
  return dados;
}

async function carregar() {
  const [m, h] = await Promise.all([
    api("/api/medicoes?limit=100"),
    api("/api/historico"),
  ]);
  estado.medicoes = m.medicoes || [];
  estado.aplicacoes = h.aplicacoes || [];
  $("atualizado").textContent =
    `${estado.medicoes.length} medição(ões) real(is) salva(s)`;
  renderKpis();
  renderAba();
}

function renderKpis() {
  const ms = estado.medicoes;
  const comTok = ms.filter((m) => m.tok_s_total);
  const melhorTok = comTok.length
    ? comTok.reduce((a, b) => (b.tok_s_total > a.tok_s_total ? b : a)) : null;
  const comLat = ms.filter((m) => m.latencia && m.latencia.media_s !== null);
  const melhorLat = comLat.length
    ? comLat.reduce((a, b) => (b.latencia.media_s < a.latencia.media_s ? b : a)) : null;
  const ultima = ms[0] || null;
  const falhas = ms.reduce((s, m) => s + (m.falhas || 0), 0);
  const cartoes = [
    ["Peak throughput", melhorTok ? `${melhorTok.tok_s_total} <small>tok/s</small>` : "—",
     melhorTok ? `${esc(melhorTok.model)} · concorrência ${esc(melhorTok.config?.concurrency)}` : "nenhuma medição ainda", false],
    ["Melhor latência média", melhorLat ? `${melhorLat.latencia.media_s} <small>s</small>` : "—",
     melhorLat ? `${esc(melhorLat.model)} · p95 ${fmt(melhorLat.latencia.p95_s, "s")}` : "nenhuma medição ainda", false],
    ["Medições salvas", ms.length, ultima ? `última: ${esc(ultima.quando)}` : "banco vazio", false],
    ["Aplicações do agente", estado.aplicacoes.length,
     estado.aplicacoes[0] ? `última: ${esc(estado.aplicacoes[0].quando)}` : "nenhuma aplicação ainda", true],
    ["Requisições com falha", falhas, "somadas nas medições salvas", true],
  ];
  $("kpis").innerHTML = cartoes.map(([rotulo, valor, detalhe, destaque]) => `
    <div class="kpi${destaque ? " destaque" : ""}">
      <div class="rotulo">${esc(rotulo)}</div>
      <div class="valor">${valor}</div>
      <div class="detalhe">${detalhe}</div>
    </div>`).join("");
}

function vazioHtml() {
  return `<div class="vazio"><strong>Nenhuma medição ainda.</strong><br>
    Suba um modelo (Ollama, vLLM…) e clique em <strong>Medir agora</strong>,
    ou rode no terminal:<br>
    <code>python3 tokvia.py medir --url http://localhost:11434/v1 --model llama3.1</code><br>
    A Tokvia não inventa número: sem medição real, o painel fica vazio.</div>`;
}

/* Gráfico de barras salmão em SVG próprio (sem biblioteca). */
function graficoBarras(itens, titulo) {
  if (!itens.length) return vazioHtml();
  const max = Math.max(...itens.map((i) => i.valor), 0.0001);
  const larguraBarra = 64, espaco = 26, altura = 240, base = 270;
  const largura = Math.max(560, itens.length * (larguraBarra + espaco) + 40);
  const barras = itens.map((item, i) => {
    const h = Math.max(3, (item.valor / max) * altura);
    const x = 30 + i * (larguraBarra + espaco);
    const y = base - h;
    return `<rect x="${x}" y="${y}" width="${larguraBarra}" height="${h}"
              fill="#e8a58c" stroke="#ff8a3d" stroke-width="1.5" rx="3"/>
            <text x="${x + larguraBarra / 2}" y="${y - 8}" fill="#f2f2f5"
              font-size="13" font-weight="700" text-anchor="middle">${esc(item.valor)}</text>
            <text x="${x + larguraBarra / 2}" y="${base + 20}" fill="#9a9aa5"
              font-size="12" text-anchor="middle">${esc(item.rotulo)}</text>`;
  }).join("");
  const grade = [0.25, 0.5, 0.75, 1].map((f) => {
    const y = base - altura * f;
    return `<line x1="20" x2="${largura - 10}" y1="${y}" y2="${y}"
              stroke="#2a2a35" stroke-dasharray="3 4"/>`;
  }).join("");
  return `<div class="cartao"><h3>${esc(titulo)}</h3>
    <svg viewBox="0 0 ${largura} 310" width="100%" role="img">${grade}${barras}
    <line x1="20" x2="${largura - 10}" y1="${base}" y2="${base}" stroke="#2a2a35"/></svg></div>`;
}

function tabelaDetalhe() {
  const ms = estado.medicoes;
  if (!ms.length) return vazioHtml();
  const toks = ms.map((m) => m.tok_s_total).filter(Boolean);
  const maxTok = Math.max(...toks, 0);
  const linhas = ms.map((m) => {
    const classeTok = m.tok_s_total && maxTok && m.tok_s_total >= maxTok * 0.9
      ? "num bom" : "num";
    return `<tr>
      <td>${esc(m.id)}</td><td>${esc(m.quando)}</td><td>${esc(m.model)}</td>
      <td>${esc(m.origem)}</td>
      <td class="num">${esc(m.config?.concurrency)}</td>
      <td class="${classeTok}">${fmt(m.tok_s_total)}</td>
      <td class="num">${fmt(m.latencia?.media_s, "s")}</td>
      <td class="num">${fmt(m.latencia?.p95_s, "s")}</td>
      <td class="num">${fmt(m.ttft_medio_s, "s")}</td>
      <td class="num">${fmt(m.tokens_saida_total)}</td>
      <td>${esc(m.ok)}/${esc(m.falhas)}</td>
      <td>${esc(m.fonte_tokens)}</td></tr>`;
  }).join("");
  return `<div class="cartao"><h3>Data &amp; Trace — medições reais salvas</h3>
    <table><thead><tr><th>#</th><th>Quando (UTC)</th><th>Modelo</th><th>Origem</th>
    <th>Concorrência</th><th>tok/s total</th><th>Lat. média</th><th>p95</th>
    <th>TTFT médio</th><th>Tokens saída</th><th>ok/falhas</th><th>Fonte tokens</th>
    </tr></thead><tbody>${linhas}</tbody></table></div>`;
}

function renderAba() {
  const painel = $("painel-aba");
  const ms = [...estado.medicoes].reverse(); // cronológico
  if (estado.aba === "performance") {
    painel.innerHTML = graficoBarras(
      ms.filter((m) => m.tok_s_total).map((m) => ({
        valor: m.tok_s_total,
        rotulo: `c=${m.config?.concurrency ?? "?"}`,
      })),
      "Total throughput — tok/s por medição (rótulo = concorrência)");
  } else if (estado.aba === "throughput") {
    painel.innerHTML = graficoBarras(
      ms.filter((m) => m.latencia?.media_s).map((m) => ({
        valor: m.latencia.media_s,
        rotulo: `c=${m.config?.concurrency ?? "?"}`,
      })),
      "Latência média (s) por medição — menor é melhor")
      + `<p class="legenda">Compare com a aba Performance: concorrência maior
         costuma subir o tok/s total e também a latência de cada resposta.
         O objetivo “custo” escolhe maior tok/s; “velocidade”, menor latência.</p>`;
  } else if (estado.aba === "trends") {
    painel.innerHTML = graficoBarras(
      ms.filter((m) => m.tok_s_total).map((m, i) => ({
        valor: m.tok_s_total, rotulo: `#${m.id ?? i + 1}`,
      })),
      "Trends — tok/s ao longo das medições salvas");
  } else if (estado.aba === "dados") {
    painel.innerHTML = tabelaDetalhe();
  } else if (estado.aba === "accuracy") {
    painel.innerHTML = `<div class="cartao"><h3>Accuracy — limite honesto</h3>
      <p class="legenda" style="font-size:14px">A Tokvia mede velocidade e custo.
      Ela <strong>não mede qualidade</strong> das respostas: trocar precisão/quantização
      pode mudar a qualidade e isso exige avaliação própria (benchmark de qualidade
      do seu caso de uso) antes de aplicar em produção.</p>
      <p class="legenda">Fonte dos tokens em cada medição está na aba Data &amp; Trace:
      “usage da resposta” é número do servidor; “estimativa por caracteres” é estimativa rotulada.</p></div>`;
  }
}

document.querySelectorAll("#abas button").forEach((botao) => {
  botao.addEventListener("click", () => {
    document.querySelectorAll("#abas button").forEach((b) => b.classList.remove("ativa"));
    botao.classList.add("ativa");
    estado.aba = botao.dataset.aba;
    renderAba();
  });
});

function filtros() {
  return {
    url: $("f-url").value.trim(),
    model: $("f-model").value.trim(),
    objetivo: $("f-objetivo").value,
  };
}

async function ocupado(botao, texto, fn) {
  const original = botao.textContent;
  botao.disabled = true;
  botao.textContent = texto;
  mensagem("");
  try {
    await fn();
  } catch (erro) {
    mensagem(String(erro.message || erro));
  } finally {
    botao.disabled = false;
    botao.textContent = original;
  }
}

$("btn-atualizar").addEventListener("click", (e) =>
  ocupado(e.target, "Atualizando…", async () => {
    await carregar();
    mensagem("Painel atualizado com as medições salvas.", true);
  }));

$("btn-medir").addEventListener("click", (e) =>
  ocupado(e.target, "Medindo endpoint real…", async () => {
    const dados = await api("/api/medir", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...filtros(),
        concurrency: Number($("f-concurrency").value || 1),
        requests: 8,
      }),
    });
    await carregar();
    const m = dados.medicao;
    mensagem(`Medição real salva: ${fmt(m.tok_s_total)} tok/s, ` +
      `latência média ${fmt(m.latencia?.media_s, "s")} (${m.ok} ok, ${m.falhas} falhas).`, true);
  }));

$("btn-aplicar").addEventListener("click", (e) =>
  ocupado(e.target, "Agente testando configurações reais…", async () => {
    const custo = $("f-custo").value;
    const tokensMes = $("f-tokens-mes").value;
    const dados = await api("/api/comparar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...filtros(),
        concorrencias: [1, 4, 8, 16],
        custo_hora_usd: custo === "" ? null : Number(custo),
        tokens_mes: tokensMes === "" ? null : Number(tokensMes),
      }),
    });
    const a = dados.aplicacao;
    const eco = a.economia;
    $("agente-resultado").innerHTML = `
      <div>Antes (concorrência ${esc(a.antes?.concurrency)}):
        <strong>${fmt(a.antes?.tok_s_total)} tok/s</strong>,
        latência média ${fmt(a.antes?.latencia_media_s, "s")}</div>
      <div>Melhor configuração (concorrência ${esc(a.config_escolhida?.concurrency)}):
        <strong>${fmt(a.depois?.tok_s_total)} tok/s</strong>,
        latência média ${fmt(a.depois?.latencia_media_s, "s")}</div>
      ${eco ? `<div class="eco">Economia projetada: US$ ${eco.economia_mes_usd}/mês
        (${eco.economia_pct}%) · US$ ${eco.economia_ano_usd}/ano</div>
        <div class="legenda">Economia é informação para você: a Tokvia cobra assinatura + GPU alugada.</div>
        <div class="legenda">${esc(eco.rotulo)}</div>`
      : `<div class="legenda">Informe custo/hora e tokens/mês para ver a economia em dólar.</div>`}
      <div class="legenda">${esc(a.nota)}</div>`;
    await carregar();
    mensagem("Agente concluiu e registrou a aplicação no histórico.", true);
  }));

// Calculadora de pagamentos (simulação): fatura = assinatura + GPU.
(function calculadoraPagamentos() {
  const entrada = document.getElementById("p-valor");
  if (!entrada) return;
  const fmtUSD = (v) => v.toLocaleString("pt-BR",
    { style: "currency", currency: "USD" });
  const atualizar = () => {
    const valor = Math.max(0, Number(entrada.value) || 0);
    document.getElementById("p-total").textContent = fmtUSD(valor);
    document.getElementById("p-nota").textContent = valor > 0
      ? "Simulação da fatura. A fatura real sai do comando tokvia.py fatura."
      : "Fatura US$ 0: nada a cobrar.";
  };
  entrada.addEventListener("input", atualizar);
  atualizar();
})();

carregar().catch((erro) => mensagem(String(erro.message || erro)));

// Biblioteca de modelos otimizados + treinamento (dados reais do catálogo).
const bib = { modelos: [], receitas: [], limites: [] };

function bibCard(m) {
  const medido = m.status === "medido";
  const custo = m.custo_1m_tokens_usd !== null && m.custo_1m_tokens_usd !== undefined
    ? `US$ ${m.custo_1m_tokens_usd}/1M tokens`
    : "custo/1M não calculado (sem custo/hora)";
  return `<div class="bib-card${medido ? " medido" : ""}">
    <span class="bib-selo ${medido ? "medido" : "aguardando"}">${medido ? "MEDIDO" : "AGUARDANDO GPU"}</span>
    <div class="nome-modelo">${esc(m.modelo)}</div>
    <div class="meta">${esc(m.tamanho)} · ${esc(m.licenca)}</div>
    ${medido
      ? `<div class="numero">${esc(m.tok_s_medido)} tok/s</div>
         <div class="meta">latência média ${esc(m.latencia_media_s)}s · ${custo}<br>
         fonte: ${esc(m.fonte_medicao)} · ${esc(m.hardware)} · ${esc(m.medido_em)}</div>`
      : `<div class="meta">Sem medição ainda. Nenhum número inventado.</div>`}
    <div class="nota">${esc(m.nota)}</div>
  </div>`;
}

function renderBiblioteca() {
  const termo = ($("bib-busca").value || "").toLowerCase();
  const status = $("bib-status").value;
  let modelos = bib.modelos.filter((m) =>
    (!status || m.status === status) &&
    (!termo || JSON.stringify(m).toLowerCase().includes(termo)));
  if ($("bib-ordem").value === "custo") {
    modelos = [...modelos].sort((a, b) =>
      (a.custo_1m_tokens_usd ?? Infinity) - (b.custo_1m_tokens_usd ?? Infinity));
  }
  $("bib-cards").innerHTML = modelos.length
    ? modelos.map(bibCard).join("")
    : `<div class="vazio">Nenhum modelo com esse filtro.</div>`;
}

function renderTreinamento() {
  const metodo = $("treino-metodo").value;
  const receitas = bib.receitas.filter((r) => !metodo || r.metodo === metodo);
  $("treino-cards").innerHTML = receitas.map((r) => `
    <div class="bib-card">
      <span class="bib-selo aguardando">${esc(r.metodo.toUpperCase())}</span>
      <div class="nome-modelo">${esc(r.nome)}</div>
      <div class="meta">base ${esc(r.modelo_base)} · ${esc(r.tarefa)}<br>
      dados: ${esc(r.formato_dados)} · ${esc(r.onde_rodar)}</div>
      <div class="nota">${esc(r.nota)}</div>
    </div>`).join("") || `<div class="vazio">Nenhuma receita com esse método.</div>`;
  $("treino-limites").textContent =
    "Limites honestos do Kaggle: " + bib.limites.join(" · ");
}

async function carregarBiblioteca() {
  const [c, t] = await Promise.all([api("/api/catalogo"), api("/api/treinamento")]);
  bib.modelos = c.catalogo.modelos || [];
  bib.receitas = t.treinamento.receitas || [];
  bib.limites = t.treinamento.limites_kaggle || [];
  renderBiblioteca();
  renderTreinamento();
}

["bib-busca", "bib-status", "bib-ordem"].forEach((id) =>
  $(id).addEventListener("input", renderBiblioteca));
$("treino-metodo").addEventListener("input", renderTreinamento);
carregarBiblioteca().catch((erro) => {
  $("bib-cards").textContent = "Catálogo indisponível: " + (erro.message || erro);
});

// Planos (Free/PRO/Team/Enterprise + GPU/hora). Pagamento não ativado:
// a conta abaixo é simulação, nada é cobrado.
const planosDados = { lista: [] };
function renderPlanos() {
  $("planos-cards").innerHTML = planosDados.lista.map((p) => `
    <div class="bib-card">
      <span class="bib-selo ${p.slug === "free" ? "medido" : "aguardando"}">${esc(p.nome.toUpperCase())}</span>
      <div class="plano-preco">${esc(p.rotulo_preco)}</div>
      <div class="meta">${esc(p.para_quem)}</div>
      <ul class="plano-inclui">${p.inclui.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>
    </div>`).join("");
  atualizarContaPlanos();
}
function atualizarContaPlanos() {
  const plano = planosDados.lista.find((p) => p.slug === $("pl-plano").value);
  const pessoas = Math.max(1, Math.floor(Number($("pl-pessoas").value) || 1));
  if (!plano || plano.preco_mensal_usd === null) {
    $("pl-total").textContent = "sob consulta";
    return;
  }
  const total = plano.por_pessoa ? plano.preco_mensal_usd * pessoas
                                 : plano.preco_mensal_usd;
  $("pl-total").textContent = total.toLocaleString("pt-BR",
    { style: "currency", currency: "USD" }) + "/mês";
}
async function carregarPlanos() {
  const r = await api("/api/planos");
  planosDados.lista = r.planos.planos || [];
  const gpu = r.planos.gpu_por_hora || {};
  $("planos-gpu").textContent = (gpu.rotulo || "") + ". " + (gpu.como_funciona || "");
  $("planos-aviso").textContent = r.planos.aviso || $("planos-aviso").textContent;
  renderPlanos();
}
["pl-plano", "pl-pessoas"].forEach((id) =>
  $(id).addEventListener("input", atualizarContaPlanos));
carregarPlanos().catch((erro) => {
  $("planos-cards").textContent = "Planos indisponíveis: " + (erro.message || erro);
});

// Para quem é: público -> plano indicado -> gancho.
async function carregarPublico() {
  const r = await api("/api/publico");
  $("publico-cards").innerHTML = (r.publico.publicos || []).map((p) => `
    <div class="bib-card">
      <span class="bib-selo ${p.plano === "free" ? "medido" : "aguardando"}">${esc(p.nome.toUpperCase())}</span>
      <div class="meta">${esc(p.gancho)}</div>
      <div class="nota">Plano indicado: <strong>${esc(p.plano_rotulo)}</strong></div>
    </div>`).join("");
}
carregarPublico().catch((erro) => {
  $("publico-cards").textContent = "Indisponível: " + (erro.message || erro);
});
