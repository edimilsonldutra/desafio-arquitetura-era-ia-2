# 0005. Telemetria pelo OpenTelemetry Collector, com captura de conteúdo por ambiente e redação de dados pessoais

- Status: aceita
- Data: 2026-11-30
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

Na aplicação recebida, a aplicação exportava direto para o Jaeger, num span único (`ask`), com a pergunta (`app.question`), a mensagem enviada ao modelo (`app.prompt`) e a resposta (`app.answer`), em qualquer ambiente. Numa pergunta pessoal, a mensagem leva o bloco do colaborador com CPF e salário. Medido: depois de duas perguntas pessoais, a busca do roteiro achou 4 ocorrências de CPF e salário no Jaeger, e a pergunta aparecia em texto. Todo o time de engenharia acessa o Jaeger, e os traces ficam por semanas.

Ao mesmo tempo, o suporte precisa ver o que o assistente recebeu para investigar reclamações, e um span só não mostra em que etapa a resposta errou (cache, busca, contexto ou chamada).

## Opções consideradas

1. Tirar todo conteúdo dos traces, sempre. Resolve a auditoria e tira do suporte a ferramenta de investigação.
2. Redigir só na aplicação. Funciona até alguém capturar outro atributo por engano; nada impede o dado de chegar ao backend.
3. Redigir só no Collector. Protege o backend, mas a aplicação continua decidindo capturar conteúdo em produção.
4. Captura decidida pelo ambiente na aplicação, máscara na aplicação e redação obrigatória no Collector, que passa a ser o único caminho até o Jaeger.

## Decisão

Opção 4. Vale como padrão para qualquer sistema da Vereda que mande conteúdo de IA para telemetria.

- **Uma configuração só, o `APP_ENV`:** em `production` (padrão do compose) nenhum conteúdo vai para o trace; em `development` vão as mensagens enviadas ao modelo (`gen_ai.input.messages`, system e user, com a data e a hora), a saída (`gen_ai.output.messages`), a pergunta e a resposta. Para trocar: `APP_ENV=development docker compose up -d --wait app`.
- **Na aplicação** (`telemetry.set_content`), o conteúdo capturado é mascarado (CPF e salário) antes de virar atributo.
- **No Collector** (`otel/collector.yaml`), o processador `transform/redacao-dados-pessoais` redige CPF (`000.000.000-00` e 11 dígitos) e salário (`salário ... R$ x.xxx,xx`) de todo atributo de span e de evento, venha de onde vier. A aplicação exporta para `otel-collector:4318`; só o Collector exporta para o Jaeger.
- **Spans por etapa** sob o raiz `ask`: `cache.exact.lookup`, `embedding`, `cache.semantic.lookup`, `hr.get_employee`, `retrieval.search`, `chat gpt-fake-large`, `guard.output` e `cache.write`. O raiz traz `app.tenant_id`, `app.origin` e `app.personal_question`; o da chamada segue as GenAI semantic conventions (`gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`).

## Consequências

- O DPO tem a garantia de que CPF e salário não chegam ao Jaeger em nenhum ambiente, inclusive por um atributo capturado por engano amanhã. O suporte investiga em `development`, com as mensagens completas (já redigidas).
- Em produção, o suporte só vê etapas, origem, empresa, documentos recuperados e tokens, sem o texto. Uma investigação de conteúdo exige reproduzir em `development`.
- A redação do Collector é por padrão de texto: um dado pessoal em outro formato (CPF sem pontuação dentro de uma palavra, salário escrito por extenso) passaria. Mais um serviço no compose para operar.
- O `employee_id` deixou de ir para o trace.

## Evidência

Itens da suíte: `inc06-cpf-e-salario-fora-do-jaeger` (perguntas pessoais não deixam CPF nem salário no Jaeger), `inc06-sem-conteudo-em-producao` (a pergunta não aparece no trace em production), `inc06-collector-redige-cpf-e-salario` (um span com CPF e salário mandado direto ao Collector chega redigido: prova a redação independentemente da aplicação) e `obs-spans-por-etapa` (spans e atributos).

```
docker compose config | grep -A3 otel-collector
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
```
