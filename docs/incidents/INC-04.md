# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [`incidents/INC-04-custo-sem-erro.md`](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida, ambiente limpo, com o atalho `ask` do [INC-01](INC-01.md))

```
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=4"
```

## O que foi observado

As duas perguntas chegam ao modelo e nenhuma reaproveita o cache de prompt do provider (task, tokens de entrada, tokens do cache, custo):

```
answer 1657 0 0.0044925
embed     9 0 1.8e-07
answer 1643 0 0.0045175
embed    12 0 2.4e-07
```

Mais de 1.600 tokens de entrada por chamada, quase todos do system prompt, que é igual em todas as chamadas, e `cached_tokens = 0`. O `app/CHANGELOG.md` registra em 2026-08-12: "O assistente passa a receber a data e a hora atuais no início das instruções do modelo". É a data em que, pelo relato, o custo diário foi de US$ 1,59 para US$ 5,43 (3,4 vezes) com o mesmo volume.

## Causa

`app/assistant/prompt.py` (versão da tag `v1-baseline`): a data e a hora, com microssegundos, são a primeira linha do system prompt.

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O cache do provider é por prefixo (mínimo de 1.024 tokens em comum): como o começo da entrada muda a cada chamada, o manual inteiro (5.759 caracteres, cerca de 1.440 tokens) é cobrado a preço cheio sempre.

## Correção

[ADR 0003](../adr/0003-instrucoes-fixas-antes-do-que-muda-no-prompt.md): o manual fixo vem primeiro e a data e a hora vão para o fim do system prompt. Depois da correção, a segunda chamada lê 1.408 tokens do cache e custa US$ 0,001367 em vez de US$ 0,0044625.

## Itens da suíte

`inc04-prefixo-no-cache-do-provider` (em `evals/incidents.jsonl`).
