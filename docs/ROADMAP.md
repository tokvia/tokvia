# Roadmap da Tokvia

## Pronto (esta versão)

- [x] CLI completa: `demo`, `instalar`, `medir`, `comparar`, `relatorio`,
  `servir`, `aplicar`, `qualidade` (v0.3.0)
- [x] Demo em 1 comando com servidor de teste local rotulado (sem GPU)
- [x] `aplicar.sh` gerado (vLLM/Ollama), sem executar sem confirmação
- [x] Guarda de qualidade simples antes/depois com alerta por tolerância
- [x] Servidor web com painel benchmark + API JSON
- [x] Agente que testa configurações reais e registra a aplicação
- [x] Banco SQLite local (medições e histórico)
- [x] Economia projetada em dólar a partir de números medidos
- [x] Testes automatizados (CLI, API, banco, agente)

## Próximos passos (na ordem)

1. **Teste em modelo real** — rodar contra Ollama/vLLM de verdade e guardar
   os primeiros números reais (antes/depois) para provar a economia.
2. **Aplicar de verdade no servidor** — o `aplicar.sh` já é gerado; falta
   o ciclo completo com acesso ao servidor do cliente: aplicar, reiniciar
   o motor e medir de novo para confirmar o ganho.
3. **Mais dimensões de teste** — variar também `max_tokens`, prompt real do
   cliente e streaming; comparar modelos diferentes no mesmo endpoint.
4. **Qualidade** — a checagem simples já existe (`qualidade`); evoluir
   para perguntas do próprio cliente e avaliação mais completa.
5. **Publicar open source** — repositório no GitHub, README com números
   reais medidos, licença Apache-2.0 (já no pacote).
6. **Empresa** — receita principal: 20% da economia (sem economia, sem
   cobrança), já calculada no relatório/API/painel; receita extra: suporte/
   integração empresarial e painel corporativo. Cobrança real (Pix/cartão)
   ainda não integrada.

## Não fazer

- Não inventar benchmark: número publicado só com medição real reproduzível.
- Não prometer economia sem medir antes/depois no servidor do cliente.
- Não guardar chave de API de cliente em banco ou log.
