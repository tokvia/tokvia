# Pagamentos Tokvia — como ativar

A Tokvia cobra **20% da economia** medida no mês. Sem economia, sem
cobrança (fatura US$ 0, nada é enviado).

Hoje o pagamento está **preparado, mas não ativado**: sem chave de
provedor configurada, tudo roda em simulação rotulada e nenhuma
cobrança real acontece. Este guia é o passo a passo para ativar
quando houver o primeiro cliente pagando.

## Métodos preparados

| Provedor | Métodos | Moeda | Variável da chave |
|---|---|---|---|
| Asaas | Pix, boleto, cartão | BRL | `ASAAS_API_KEY` |
| Mercado Pago | Pix, boleto, cartão | BRL | `MERCADO_PAGO_ACCESS_TOKEN` |
| Stripe | cartão internacional, transferência | USD | `STRIPE_SECRET_KEY` |

## Passo a passo para ativar de verdade

1. **Empresa primeiro.** Para receber de empresa cliente com nota
   fiscal, abra um MEI (começo) e depois microempresa conforme o
   faturamento. Não precisa abrir nada antes do primeiro cliente.
2. **Conta no provedor.** Crie a conta direto no site do provedor
   (asaas.com, mercadopago.com.br ou stripe.com), com os dados da
   empresa. **Dados pessoais e bancários vão só no site do provedor —
   nunca no chat, nunca no código, nunca no GitHub.**
3. **Pegue a chave de API** no painel do provedor:
   - Asaas: Configurações → Integrações → Chave de API.
   - Mercado Pago: Suas integrações → sua aplicação → Credenciais
     de produção → Access Token.
   - Stripe: Developers → API keys → Secret key.
   Comece pelas chaves de **teste/sandbox** de cada provedor.
4. **Configure a chave só no ambiente** da máquina que vai cobrar
   (nunca cole a chave em arquivo do projeto):

   ```bash
   export ASAAS_API_KEY="sua-chave-aqui"
   # ou
   export MERCADO_PAGO_ACCESS_TOKEN="seu-token-aqui"
   # ou
   export STRIPE_SECRET_KEY="sua-chave-aqui"
   ```

5. **Simule antes de cobrar** (sem `--enviar`, nada sai da máquina):

   ```bash
   python3 tokvia.py fatura --economia-mensal 3000 --provedor asaas --metodo pix --cambio 5.40
   ```

   Saída: economia US$ 3.000, cobrança Tokvia US$ 600 (20%),
   líquido do cliente US$ 2.400, e o payload que seria enviado.
   Para provedores em real, informe `--cambio` (US$ → R$ do dia);
   sem câmbio a fatura avisa e não deixa enviar.
6. **Cobre de verdade** com `--enviar`. A CLI mostra o valor e pede
   para digitar `COBRAR`. Sem digitar, nada é enviado:

   ```bash
   python3 tokvia.py fatura --economia-mensal 3000 --provedor asaas --metodo pix --cambio 5.40 --cliente ID_DO_CLIENTE_NO_ASAAS --enviar
   ```

   - Asaas: `--cliente` é o id do cliente cadastrado no Asaas
     (crie o cliente no painel/API do Asaas antes).
   - Mercado Pago: use `--cliente-email` com o e-mail do pagador.
     Cartão no Mercado Pago exige token do cartão gerado no
     checkout deles; Pix e boleto funcionam direto.
   - Stripe: gera um link de Checkout para o cliente pagar com
     cartão internacional ou transferência (transferência precisa
     estar habilitada na conta Stripe).

## Regras de segurança (já no código)

- Chave só por variável de ambiente; nunca salva, nunca logada,
  nunca exibida na requisição de simulação.
- Sem chave ou sem digitar `COBRAR`: simulação, nada enviado.
- Economia zero ou negativa: fatura US$ 0, nada enviado.
- Valor em real sem câmbio informado: envio bloqueado.

## O que ainda falta para produção

- Conta de provedor ativa com CNPJ e nota fiscal.
- Cadastro de clientes no provedor e contrato com o cliente
  (a economia cobrada precisa estar no contrato).
- Webhook para confirmar pagamento e dar baixa na fatura.
- Régua de cobrança mensal automática (hoje a fatura é manual,
  um comando por cliente/mês).
