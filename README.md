# Tokvia

Biblioteca de **eficiência computacional**: cada modelo com **etiqueta de
custo** medido de verdade, para escolher o mais barato que resolve. O
**Kaggle** mede e treina na GPU grátis, a **Tokvia** otimiza e cataloga com
número real, e o **Replicate** roda o modelo por API, pagando por segundo
de GPU (repasse).

Sem simulação. Se o endpoint não responde, ela mostra o erro — nenhum
número é inventado. Sem medição salva, o painel fica vazio.

Versão **0.7.0** (81 testes automatizados passando).

## Comece aqui: 1 comando, sem modelo real

Não tem Ollama, vLLM nem GPU? Rode a demo. Ela sobe um **servidor de
teste local** (não é modelo de IA real) e já roda medir + comparar contra
ele, para você ver a Tokvia funcionando na sua máquina:

```bash
unzip tokvia-completo.zip
cd tokvia
python3 tokvia.py demo
```

Os números da demo são medições HTTP reais contra o servidor de teste —
servem para validar a instalação, **não** são velocidade de inferência.

Para verificar a instalação (Python, arquivos e testes, com OK/erro):

```bash
./instalar.sh
# ou: python3 tokvia.py instalar
```

## Requisitos

- Python 3.10 ou mais novo. Só biblioteca padrão: **nenhum `pip install`**.
- Para medir de verdade: um servidor de inferência rodando com API
  compatível com a da OpenAI: vLLM, Ollama, llama.cpp server ou LM Studio.
  (Para a demo, não precisa de nada disso.)

## Estrutura do projeto

```
tokvia/
├── tokvia.py          CLI + motor de medição (demo, instalar, aplicar, qualidade)
├── instalar.sh        verifica a instalação e diz OK/erro
├── rodar.sh           sobe Ollama (se houver) + painel Tokvia
├── agent.py           agente que testa configurações e escolhe a melhor
├── server.py          servidor web (painel + API JSON)
├── backend/
│   ├── db.py          banco SQLite (tokvia.db)
│   ├── catalogo.py    biblioteca de eficiência (etiqueta de custo)
│   ├── planos.py      Free/PRO/Team/Enterprise + GPU por hora
│   ├── publico.py     para quem é (público -> plano -> gancho)
│   ├── treinamento.py receitas LoRA/QLoRA/fine-tuning
│   ├── replicate.py   rodar modelo por API (paga por segundo)
│   └── pagamentos.py  fatura assinatura/GPU (Asaas/Mercado Pago/Stripe)
├── dados/
│   ├── catalogo.json      modelos medidos e aguardando GPU
│   ├── planos.json        tabela de planos e GPU por hora
│   ├── publico.json       públicos e plano indicado de cada um
│   └── treinamento.json   receitas e conjuntos de dados
├── kaggle/
│   └── tokvia_kaggle.py   medir/treinar na GPU grátis do Kaggle
├── frontend/
│   ├── index.html     painel benchmark
│   ├── style.css      cores Tokvia (preto, rosa, salmão, laranja)
│   └── app.js         lógica do painel (busca a API, desenha gráficos)
├── docs/
│   ├── BIBLIOTECA.md  catálogo, Kaggle, treinamento e Replicate
│   ├── ARQUITETURA.md como as peças se encaixam
│   ├── PAGAMENTOS.md  como ativar Pix/boleto/cartão
│   └── ROADMAP.md     próximos passos
├── tests/             testes automatizados
├── CONTRIBUTING.md
├── LICENSE            Apache-2.0
└── README.md          este arquivo
```

## Rodar no Kali Linux (passo a passo)

```bash
unzip tokvia-completo.zip
cd tokvia
python3 server.py
```

Abra no navegador: **http://127.0.0.1:8765**

O painel abre vazio (nenhuma medição ainda). Isso é o certo: número só
aparece depois de medir um endpoint real.

### Medir com Ollama

```bash
# em outro terminal: instale e suba um modelo
ollama pull llama3.1
ollama serve
```

No painel, deixe URL `http://localhost:11434/v1` e modelo `llama3.1`, e
clique em **Medir agora**. Depois clique em **Aplicar melhor configuração**:
o agente testa as concorrências 1/4/8/16, escolhe a melhor e mostra
antes/depois. Informe custo/hora e tokens/mês para ver a economia em dólar.

### Medir com vLLM

```bash
python3 -m vllm.entrypoints.openai.api_server --model <modelo> --port 8000
```

No painel: URL `http://localhost:8000/v1`, modelo = nome servido pelo vLLM.

### Endpoint com chave de API

A chave fica só no servidor, por variável de ambiente. Nunca no navegador,
nunca salva no banco:

```bash
export TOKVIA_API_KEY='sua-chave'
python3 server.py
```

## Linha de comando (sem painel)

```bash
# Demo em 1 comando (servidor de teste local, não é IA real)
python3 tokvia.py demo

# Verificar instalação (Python, arquivos, testes)
python3 tokvia.py instalar

# Medir um endpoint real
python3 tokvia.py medir --url http://localhost:11434/v1 --model llama3.1 \
  --requests 8 --concurrency 2 --salvar tokvia-medicoes.json

# Comparar concorrências e receber a recomendação
python3 tokvia.py comparar --url http://localhost:11434/v1 --model llama3.1 \
  --objetivo custo

# Agente direto (registra a aplicação no tokvia.db)
python3 agent.py --url http://localhost:11434/v1 --model llama3.1 \
  --custo-hora-usd 2.50 --tokens-mes 50000000

# Economia a partir de medições salvas em JSON
python3 tokvia.py relatorio --antes antes.json --depois depois.json \
  --custo-hora-usd 2.50 --tokens-mes 50000000

# Painel simples a partir do JSON de medições
python3 tokvia.py servir --dados tokvia-medicoes.json
```

### Aplicar a configuração (gera o script, não executa sozinho)

A partir da melhor configuração medida, a Tokvia gera o `aplicar.sh` com
os comandos prontos de vLLM e Ollama. **Ela não executa nada**: quem roda
é você, no seu servidor.

```bash
# A partir das medições salvas pelo 'comparar --salvar'
python3 tokvia.py aplicar --medicoes tokvia-medicoes.json \
  --max-model-len 8192 --gpu-memory-utilization 0.90

# Ou direto, informando modelo e concorrência
python3 tokvia.py aplicar --model llama3.1 --concorrencia 8

# Você aplica, escolhendo o motor:
./aplicar.sh vllm      # sobe o vLLM com --max-num-seqs etc.
./aplicar.sh ollama    # sobe o Ollama com OLLAMA_NUM_PARALLEL
```

Com `--executar --motor vllm`, a Tokvia roda o script **só depois** de
você digitar `APLICAR` para confirmar.

### Guarda de qualidade (checagem simples antes/depois)

Antes de trocar a configuração, compare as respostas de um conjunto fixo
de perguntas. Se degradar além da tolerância (padrão 20%), ela alerta.
É checagem simples de similaridade de texto, não avaliação completa.

```bash
# Salva as respostas de antes e compara com o endpoint novo
python3 tokvia.py qualidade \
  --antes-url http://localhost:11434/v1 --model llama3.1 \
  --salvar-antes respostas-antes.json \
  --depois-url http://localhost:8000/v1

# Depois, reusando o arquivo de antes
python3 tokvia.py qualidade --antes-json respostas-antes.json \
  --depois-url http://localhost:8000/v1 --model llama3.1
```

## Biblioteca de modelos e treinamento

```bash
# Catálogo: 1 modelo medido de verdade, os demais aguardando GPU
python3 tokvia.py catalogo listar

# Receitas de treinamento (LoRA/QLoRA/fine-tuning) para o Kaggle
python3 tokvia.py treinar

# Rodar no Replicate (sem REPLICATE_API_TOKEN, explica e não executa)
python3 tokvia.py rodar --modelo meta/meta-llama-3.1-8b-instruct --prompt "oi"
```

Fluxo: **Kaggle treina** na GPU grátis → modelo treinado é **medido pela
Tokvia** e entra no catálogo → **Replicate roda** por API (GPU alugada).
Número só entra no catálogo se foi medido; receita
não promete resultado. Detalhes e limites honestos do Kaggle (cota
semanal, sessão com tempo máximo) em `docs/BIBLIOTECA.md`.


## API JSON

| Rota | O que faz |
|---|---|
| `GET /api/medicoes` | medições reais salvas |
| `POST /api/medir` | mede o endpoint informado e salva |
| `POST /api/comparar` | agente testa configurações e escolhe a melhor |
| `GET /api/historico` | aplicações do agente |
| `POST /api/relatorio` | economia em dólar (antes/depois) |
| `GET /api/catalogo` | biblioteca de modelos otimizados |
| `GET /api/treinamento` | receitas e conjuntos de dados |
| `GET /api/planos` | planos Free/PRO/Team/Enterprise + GPU/hora |
| `GET /api/publico` | para quem é (público -> plano -> gancho) |

Exemplo:

```bash
curl -X POST http://127.0.0.1:8765/api/medir \
  -H 'Content-Type: application/json' \
  -d '{"url":"http://localhost:11434/v1","model":"llama3.1","requests":8,"concurrency":2}'
```

## Como programar e estender

- **Medição** (como fala com o endpoint, latência, tok/s): `tokvia.py`,
  função `medir()`. É o coração; CLI, agente e servidor usam ela.
- **Regra de escolha e economia**: `tokvia.py`, funções `escolher_melhor()`
  e `calcular_economia()` — lógica pura, fácil de testar.
- **Agente** (quais configurações testar, antes/depois): `agent.py`,
  função `aplicar_melhor_configuracao()`.
- **Banco** (tabelas e consultas): `backend/db.py`.
- **API e rotas**: `server.py`, classe `HandlerTokvia`.
- **Painel** (visual, KPIs, gráfico, tabela): `frontend/` — HTML, CSS e JS
  puros, sem framework. O gráfico de barras é SVG gerado em `app.js`.

## Testes

```bash
python3 -m unittest discover -s tests -v
```

Os testes usam um endpoint falso local (imita a API da OpenAI) e porta
efêmera. Eles provam que CLI, API, banco e agente funcionam — **não** são
teste em GPU nem em modelo real. Isso depende do servidor que você subir.

## Limites honestos

- O agente **não reinicia nem reconfigura o servidor do cliente** sozinho.
  "Aplicar" = medir, escolher a melhor configuração, registrar e **gerar o
  `aplicar.sh`** com o comando pronto. Quem executa é o usuário, no
  servidor dele (ou a Tokvia com `--executar` + confirmação digitada).
- A guarda de qualidade é uma **checagem simples** de similaridade de
  texto em perguntas fixas — não é avaliação completa de qualidade.
- Economia é **projeção** sobre tok/s medidos e custo/volume informados.
- Catálogo: modelo sem medição fica "aguardando GPU", sem número.
  Kaggle tem cota semanal e sessão com tempo máximo: serve para medir
  e treinar modelo pequeno/médio, não para produção.
- Tokens vêm do `usage` da resposta; se o endpoint não mandar, a Tokvia
  rotula como estimativa por caracteres. Nunca inventa número.

## Para quem é

Estratégia de atração: **grátis atrai desenvolvedor e universidade;
empresa paga** modelo privado, segurança e economia provada. Mapa em
`dados/publico.json` (`python3 tokvia.py publico`):

| Público | Gancho | Plano indicado |
|---|---|---|
| **Desenvolvedores** | biblioteca grátis, cada modelo com etiqueta de custo | Free |
| **Startups** | rode e treine sem comprar GPU | PRO ou Team |
| **Empresas** | modelos privados + economia provada em dólar | Team |
| **Enterprise** | segurança, suporte, painel corporativo | Enterprise |
| **Laboratórios** | medições reproduzíveis, benchmark aberto | Free |
| **Universidades** | grátis para pesquisa/ensino, receitas de treino | Free |

## Modelo de receita

Biblioteca pública **grátis** atrai todo mundo; quem precisa de modelo
privado e segurança paga assinatura. Tabela em `dados/planos.json`:

| Plano | Preço | Para quem |
|---|---|---|
| **Free** | US$ 0 | biblioteca pública, medições, receitas de treino |
| **PRO** | US$ 9/mês | limites maiores, modelos privados, créditos |
| **Team** | US$ 20/pessoa/mês | modelos privados da empresa, segurança, controle de acesso |
| **Enterprise** | sob consulta | segurança avançada, suporte, painel corporativo |

- **Aluguel de GPU por hora** a partir de **US$ 0,50/hora** (tabela de
  referência). **Começamos alugando GPU, sem comprar placa:** Kaggle grátis
  para medir e treinar; Replicate alugado por segundo para o cliente rodar
  (repasse). A Tokvia não tem GPU própria.
- **Receita: só assinaturas + GPU alugada por hora.** A economia
  antes/depois é mostrada como informação para o cliente, sem cobrança
  sobre ela.
- Pagamentos **preparados, ainda não ativados**: nenhuma assinatura ou
  cobrança real é feita ainda (sem provedor conectado). A conta dos planos
  é simulação:

```bash
python3 tokvia.py planos
python3 tokvia.py planos --plano team --pessoas 5 --horas-gpu 10
# Team: US$ 20 x 5 pessoas = US$ 100/mês (simulação, nada é cobrado)
```

- Fatura da assinatura/GPU **preparada, ainda não ativada**: fatura mensal
  via Asaas ou Mercado Pago (Pix, boleto, cartão no Brasil) e Stripe
  (cartão internacional, transferência). Sem chave de provedor no
  ambiente, tudo é simulação rotulada e nada é cobrado. Para ativar,
  veja `docs/PAGAMENTOS.md`:

```bash
# Simulação da fatura (nada é enviado)
python3 tokvia.py fatura --plano team --pessoas 5 --provedor asaas --metodo pix --cambio 5.40
# Team 5 pessoas = US$ 100/mês (simulação, nada é enviado)
```

## Medição real registrada (2026-12-17)

Primeira medição da Tokvia contra um **modelo real**, num computador com Kali Linux ( CPU de 4 núcleos, 3,6 GB de RAM, **sem GPU**), com
Ollama 0.40.23 e o modelo **qwen2.5:0.5b** (397 MB):

| Concorrência | tok/s total | Latência média | p95 |
|---:|---:|---:|---:|
| 1 | **20,68** | 4,54 s | 4,77 s |
| 2 | 20,12 | 8,24 s | 9,84 s |
| 4 | 20,13 | 15,32 s | 19,61 s |

Resultado honesto: nessa CPU fraca, aumentar a concorrência **não**
aumenta o tok/s total — só aumenta a latência. A melhor configuração
medida foi concorrência 1. Com custo/volume de **exemplo**
(US$ 2,50/hora, 50 milhões de tokens/mês), o relatório deu economia
**US$ 0/mês**. Em GPU/servidor maior, o ganho de configuração tende a
aparecer; é lá que a Tokvia prova economia.

Exemplo **hipotético** (não é medição): se uma configuração dobra a
velocidade (100 → 200 tok/s) num servidor de US$ 2,50/hora com 50
milhões de tokens/mês, a economia projetada é de cerca de US$ 174/mês
para o cliente — informação do relatório, sem cobrança sobre ela.

## Rodar tudo com 1 comando

```bash
./rodar.sh
# sobe o Ollama (se instalado e parado) e abre o painel Tokvia
# painel: http://127.0.0.1:8765
```

O painel segue o modelo Tokvia: preto/grafite, rosa/magenta,
salmão/laranja, logo de rota pixelada rosa, formato benchmark denso
(KPIs, abas Performance / Throughput vs Latency / Trends /
Data & Trace / Accuracy, barras salmão, tabela heatmap) e o agente
que aplica a melhor configuração medindo antes/depois.

## Licença

Apache-2.0. Veja `LICENSE`.
