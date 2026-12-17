# Biblioteca Tokvia: modelos otimizados e treinamento

A Tokvia é a biblioteca de modelos **provados e baratos de rodar** e de
**receitas de treinamento** prontas. O núcleo continua o mesmo: medir de
verdade, otimizar e cobrar **20% da economia** (sem economia, sem cobrança).

## O fluxo

1. **Kaggle mede e treina** na GPU grátis.
2. **Tokvia otimiza e cataloga** com número real medido.
3. **Replicate roda** por API, pagando por segundo de GPU (repasse).
4. **Tokvia cobra 20%** da economia gerada pela otimização.

## Catálogo de modelos (`dados/catalogo.json`)

Cada entrada tem: modelo, licença, tamanho, tok/s medido, latência,
custo estimado por 1M tokens (só quando há medição **e** custo/hora
informado), melhor configuração, fonte da medição
(Kaggle/Replicate/local), hardware, data e status.

Regra de ouro: **número só entra se foi medido**. Modelo sem medição
fica `aguardando_medicao_gpu`, com os campos de medição nulos.

```bash
python3 tokvia.py catalogo listar
python3 tokvia.py catalogo listar --status medido
python3 tokvia.py catalogo importar resultado.json
```

Hoje o catálogo tem 1 medição real (qwen2.5:0.5b em CPU, 20,68 tok/s,
17/12/2026) e modelos populares aguardando medição em GPU.

## Medir e treinar no Kaggle (`kaggle/tokvia_kaggle.py`)

No notebook do Kaggle, com a GPU ligada:

```bash
# medir um modelo
python tokvia_kaggle.py --modelo qwen2.5:7b --slug qwen2.5-7b

# treinar LoRA e medir em seguida
python tokvia_kaggle.py --treinar --modelo-base Qwen/Qwen2.5-0.5B \
    --dataset dados.jsonl --saida-modelo tokvia-meu-modelo
```

O script detecta a GPU (nvidia-smi/torch), mede com Ollama se ele
estiver rodando ou com transformers, treina LoRA se a pilha
(transformers/peft/datasets) estiver instalada — sem ela, para com
erro claro, sem fingir treino — e exporta `resultado.json` para
importar no catálogo.

**Limites honestos do Kaggle:** cota semanal de GPU, sessão com tempo
máximo, disco e RAM limitados. Serve para medir e treinar modelo
pequeno/médio com LoRA/QLoRA. Não serve para atender cliente em
produção nem treinar modelo grande do zero.

## Treinamento (`dados/treinamento.json`)

Receitas prontas de **LoRA, QLoRA e fine-tuning** e o formato dos
conjuntos de dados (JSONL com `prompt`/`resposta`):

```bash
python3 tokvia.py treinar
python3 tokvia.py treinar --metodo qlora
```

Receita não promete resultado: tempo, memória e qualidade dependem do
modelo, dos dados e da GPU. O modelo treinado só entra no catálogo
depois de treino e medição reais. Dado de cliente precisa ser
anonimizado antes do treino — nunca suba dado pessoal para o Kaggle.

## Rodar no Replicate

```bash
export REPLICATE_API_TOKEN=seu-token   # nunca cole em chat nem no código
python3 tokvia.py rodar --modelo meta/meta-llama-3.1-8b-instruct \
    --prompt "Explique inferência de IA em uma frase."
```

Sem o token, o comando explica como ativar e **não executa nada**.
O Replicate cobra por segundo de GPU do modelo escolhido: isso é
repasse. A margem da Tokvia vem da otimização, não da hospedagem.
Confira o preço por segundo na página do modelo antes de rodar.
