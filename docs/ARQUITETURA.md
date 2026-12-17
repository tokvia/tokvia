# Arquitetura da Tokvia

Direto: a Tokvia mede inferência de verdade, compara configurações reais de
requisição, escolhe a melhor e mostra a economia projetada em dólar.
Nenhum número é simulado. Sem medição, o painel fica vazio.

## Peças

```
tokvia/
├── tokvia.py        CLI + motor (demo/instalar/medir/comparar/aplicar/qualidade)
├── instalar.sh      verifica a instalação e diz OK/erro
├── agent.py         agente: testa configurações, escolhe a melhor, registra
├── server.py        servidor web: painel + API JSON (http.server)
├── backend/
│   └── db.py        banco SQLite (medições e aplicações)
├── frontend/
│   ├── index.html   estrutura do painel benchmark
│   ├── style.css    cores Tokvia: preto/grafite, rosa, salmão, laranja
│   └── app.js       busca a API, desenha KPIs, gráfico SVG e tabela
├── docs/            esta documentação e o roadmap
└── tests/           testes (unittest, endpoint falso local)
```

Tudo Python 3.10+ só com biblioteca padrão e HTML/CSS/JS puro.
Zero `pip install`. Roda no Kali com `python3 server.py`.

## Fluxo

1. Você sobe um modelo de verdade (Ollama, vLLM, llama.cpp, LM Studio).
2. No painel ou na CLI, informa URL e modelo.
3. `tokvia.medir()` faz requisições reais ao endpoint compatível com OpenAI
   (`/v1/chat/completions`) e mede latência, TTFT (com streaming), tokens
   (do `usage` da resposta; sem usage, estimativa rotulada) e tok/s total.
4. O agente (`agent.py`) repete a medição variando a concorrência
   (1/4/8/16), escolhe a melhor pelo objetivo e registra antes/depois.
5. Medições e aplicações ficam no SQLite `tokvia.db`.
6. A economia é projeção: tok/s medidos + custo/hora e volume que você informa.

## API JSON (server.py)

| Rota | O que faz |
|---|---|
| `GET /api/medicoes` | medições reais salvas |
| `POST /api/medir` | mede o endpoint informado e salva |
| `POST /api/comparar` | agente testa configurações e escolhe a melhor |
| `GET /api/historico` | aplicações do agente registradas |
| `POST /api/relatorio` | economia em dólar (antes/depois) |
| `GET /api/saude` | serviço no ar + versão |

## Segurança

- Servidor escuta em `127.0.0.1` por padrão (só a sua máquina).
- Chave de API do endpoint medido só via variável de ambiente
  `TOKVIA_API_KEY` no servidor. Nunca salva no banco, nunca em log,
  nunca vem do navegador.
- Sem conta, sem nuvem, sem telemetria: tudo local.

## Modelo de receita

- **20% da economia** comprovada/estimada sobre as medições antes/depois.
  **Sem economia, sem cobrança.** A taxa é configurável
  (`TAXA_COBRANCA_PADRAO` em `tokvia.py`, `--taxa-cobranca` na CLI/API).
- O relatório mostra sempre três números em dólar: economia bruta,
  cobrança Tokvia (20%) e economia líquida do cliente (80%).
- Receita extra: suporte/integração empresarial e painel corporativo.
- Nesta versão **não há cobrança real integrada** (sem Pix/cartão):
  o cálculo é projeção sobre medições reais e custo/volume informados.

## Limites honestos

- O agente **não reinicia nem reconfigura o servidor do cliente** sozinho.
  "Aplicar" = medir, escolher a melhor configuração, registrar e gerar o
  `aplicar.sh` (vLLM/Ollama) com os parâmetros recomendados. Quem executa
  é o usuário; com `--executar`, só após digitar a confirmação `APLICAR`.
- A guarda de qualidade (`qualidade`) é checagem simples de similaridade
  de texto em perguntas fixas, não avaliação completa de qualidade.
- A `demo` usa servidor de teste local rotulado (não é modelo de IA real)
  só para validar a instalação sem Ollama/GPU.
- Economia é projeção sobre números medidos/informados, não garantia.
