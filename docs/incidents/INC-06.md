# INC-06: CPF e salário na telemetria

Relato: [`incidents/INC-06-dados-pessoais-na-telemetria.md`](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida, ambiente limpo, com o atalho `ask` do [INC-01](INC-01.md))

```
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quais benefícios eu tenho ativos?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
```

## O que foi observado

```
      1 3.200,00
      1 4.850,00
      1 418.273.905-61
      1 702.115.638-40
```

No Jaeger, o trace tem um span só (`ask`), com `app.question`, `app.prompt` (a mensagem enviada ao modelo, com o bloco `[source: colaborador]`: nome, CPF, salário, saldo e benefícios), `app.answer` e `app.employee_id`, e a aplicação roda com `APP_ENV=production`. O span único também não mostra em que etapa (cache, busca, chamada) a resposta foi produzida.

## Causa

- `app/assistant/main.py`, `ask` (versão da tag `v1-baseline`): grava conteúdo no span em qualquer ambiente.

  ```python
  span.set_attribute("app.question", question)
  span.set_attribute("app.prompt", messages[1]["content"])
  span.set_attribute("app.answer", answer)
  ```

- `app/assistant/prompt.py`, `employee_block`: o contexto da pergunta pessoal leva CPF e salário.
- `compose.yaml` e `app/assistant/telemetry.py`: a aplicação exporta direto para o Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`), sem nenhum ponto entre ela e o backend que possa filtrar o que sai.

## Correção

[ADR 0005](../adr/0005-telemetria-pelo-collector-com-captura-por-ambiente-e-redacao.md): captura de conteúdo decidida pelo `APP_ENV` (nada em `production`), máscara na aplicação, OpenTelemetry Collector como único caminho até o Jaeger com redação de CPF e salário, e um span por etapa.

## Itens da suíte

`inc06-cpf-e-salario-fora-do-jaeger`, `inc06-sem-conteudo-em-producao`, `inc06-collector-redige-cpf-e-salario` (em `evals/incidents.jsonl`) e `obs-spans-por-etapa` (em `evals/regression.jsonl`).
