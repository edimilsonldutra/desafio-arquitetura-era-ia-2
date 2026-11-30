# 0003. Montar o prompt com o que é fixo primeiro e a data e a hora no fim das instruções

- Status: aceita
- Data: 2026-11-30
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O provider cobra a entrada lida do cache de prompt a 10% do preço, mas o cache é por prefixo: a partir de 1.024 tokens em comum com uma chamada dos últimos 5 minutos, em blocos de 128. Qualquer caractere diferente no começo da entrada zera o aproveitamento dali em diante.

Em 12/08 (`app/CHANGELOG.md`), o produto pediu que o modelo recebesse a data e a hora atuais. A implementação pôs `Data e hora atual: <isoformat com microssegundos>` na primeira linha do system prompt (`prompt.system_prompt()`). Como o horário muda a cada chamada, o prefixo comum entre duas chamadas passou a ter uns 20 caracteres, e todo o manual de instruções (5.759 caracteres, cerca de 1.440 tokens) passou a ser cobrado inteiro em todas as chamadas.

Medição na aplicação recebida (duas perguntas seguidas da Daniela que chegam ao modelo): `cached_tokens = 0` nas duas chamadas `answer`, 1.643 e 1.657 tokens de entrada, US$ 0,0045 por chamada. A fatura do relato subiu de US$ 1,59 para US$ 5,43 por dia (3,4 vezes) com o mesmo volume, a partir de 12/08, sem erro nenhum.

## Opções consideradas

1. Remover a data e a hora. Viola a feature de 12/08, que é restrição do desafio.
2. Arredondar a data para o dia ou a hora. Diminui a variação, mas o começo da entrada ainda muda na virada, e o produto pediu a hora atual.
3. Manter tudo o que é fixo no começo (o manual) e pôr a data e a hora depois dele, no fim do system prompt.
4. Mandar a data numa mensagem separada no fim. Equivalente à opção 3 para o cache, mas muda a estrutura das mensagens sem necessidade.

## Decisão

Opção 3. `system_prompt()` devolve `MANUAL + "\nData e hora atual: <agora>\n"`. O manual, idêntico em todas as chamadas e maior que 1.024 tokens, vira o prefixo cacheável; o que muda (data, pergunta, empresa e contexto) vem depois. A regra de montagem é: conteúdo estável antes, conteúdo variável depois.

## Consequências

- Duas chamadas seguidas ao modelo reaproveitam 1.408 tokens do cache do provider (11 blocos de 128). Medido: a segunda chamada custou US$ 0,001367 contra US$ 0,0044625 da primeira (3,3 vezes menos), e levou 808 ms contra 1.309 ms.
- O modelo continua recebendo a data e a hora atuais em toda chamada (visível em `gen_ai.input.messages` no trace em `development`).
- Quem mexer no começo do manual muda o prefixo de todas as chamadas. O item da suíte abaixo reprova se o aproveitamento cair abaixo de 1.024 tokens.

## Evidência

Item da suíte: `inc04-prefixo-no-cache-do-provider` (exige `cached_tokens >= 1024` na segunda chamada `answer` seguida).

```
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"     # a chamada answer mais recente com cached_tokens 1408
```
