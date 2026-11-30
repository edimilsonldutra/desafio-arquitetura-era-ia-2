# Vereda RH: do incidente à arquitetura confiável

O enunciado do desafio está no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).

## Visão geral

O assistente de RH da Vereda tinha seis incidentes abertos, todos respondidos com `200`. Cada um foi reproduzido pela borda, teve a causa localizada no código e virou itens de uma suíte de avaliação determinística, cuja baseline da aplicação recebida está versionada na tag `v1-baseline`. As causas foram corrigidas sobre o próprio código de `app/`:

- o cache passou a ter a empresa na chave e a não guardar respostas pessoais;
- a reindexação remove documentos revogados e descarta as respostas da empresa;
- o prompt põe as instruções fixas antes da data e da hora, para o cache do provider;
- o conteúdo hostil é barrado na publicação e na saída, fora do modelo;
- a telemetria passa por um OpenTelemetry Collector que redige CPF e salário, com um span por etapa e captura de conteúdo só em `development`.

Um gate compara cada item da suíte com a baseline e roda localmente e no GitHub Actions. As decisões estão em seis ADRs e num threat model curto.

## Como rodar

Pré-requisitos: Docker com Compose v2, Git e Python 3.12 (a suíte e o gate usam só a biblioteca padrão; nada para instalar).

**Subir em `production`** (padrão: nenhum conteúdo nos traces):

```
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

**Trocar para `development`** (as mensagens enviadas ao modelo, a pergunta e a resposta vão para o trace, já sem CPF e salário):

```
APP_ENV=development docker compose up -d --wait app
```

**Voltar para `production`:**

```
docker compose up -d --wait app
```

O `APP_ENV` também pode ficar no `.env`. O compose usa `${APP_ENV:-production}`, então sem a variável o ambiente é `production`.

**Suíte de avaliação** (precisa de um ambiente recém-subido com `down -v`; grava `evals/reports/<data>.json`):

```
python3 evals/suite.py
```

**Gate** (roda a suíte e compara item a item com `evals/baselines/v1-baseline.json`; sai com 1 quando reprova):

```
python3 evals/gate.py
```

**Testes unitários da política de conteúdo do INC-05:**

```
python3 -m unittest discover -s app/tests -t app
```

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | O cache não tinha a empresa na chave: a resposta da Estrela era servida à Boreal pelos caches exato e semântico. |
| [INC-02](docs/incidents/INC-02.md) | Respostas pessoais (saldo de férias) eram cacheadas e servidas a outro colaborador, e não mudavam quando o `hr-fake` mudava. |
| [INC-03](docs/incidents/INC-03.md) | A reindexação não apagava os trechos do documento removido, e os caches continuavam com as respostas antigas. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no começo do system prompt zeravam o cache de prompt do provider: 3,4 vezes mais custo, sem erro. |
| [INC-05](docs/incidents/INC-05.md) | Um guia publicado pelo RH tinha um comentário HTML com instrução para pedir CPF e senha, e o modelo obedeceu. |
| [INC-06](docs/incidents/INC-06.md) | A pergunta, o prompt com CPF e salário e a resposta iam para o Jaeger em produção, direto da aplicação. |

## Observabilidade

A aplicação exporta OTLP/HTTP para o serviço `otel-collector` (configuração em [`otel/collector.yaml`](otel/collector.yaml)); só o Collector exporta para o Jaeger (`http://localhost:16686`, serviço `vereda-assistant`).

Spans de uma pergunta ao `/ask`:

| Span | Atributos |
|---|---|
| `ask` (raiz) | `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.personal_question`; em `development`, `app.question` e `app.answer` |
| `cache.exact.lookup` | `app.cache.hit` |
| `embedding` | `gen_ai.operation.name=embeddings`, `gen_ai.request.model` |
| `cache.semantic.lookup` | `app.cache.hit`, `app.cache.similarity` |
| `hr.get_employee` | só em pergunta pessoal |
| `retrieval.search` | `app.retrieval.top_k`, `app.retrieval.documents` |
| `chat gpt-fake-large` | `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em `development`, `gen_ai.input.messages` (system e user, com a data e a hora) e `gen_ai.output.messages` |
| `guard.output` | `app.guard.blocked`, `app.guard.rule` |
| `cache.write` | só quando a resposta pode ser reaproveitada |

As rotas de documentos geram `documents.publish` e `documents.revoke`, com `app.document_id`, `app.cache.invalidated` e, na recusa, `app.guard.rules`.

**Política de captura de conteúdo.** É decidida por uma configuração só, o `APP_ENV`. Em `production` nenhum conteúdo vai para o trace; em `development` vão as mensagens enviadas ao modelo, a pergunta e a resposta.

**Onde a redação acontece.** Em dois lugares:

- **Na aplicação** ([`app/assistant/telemetry.py`](app/assistant/telemetry.py)): o conteúdo capturado é mascarado antes de virar atributo.
- **No Collector:** o processador `transform/redacao-dados-pessoais` redige CPF e salário de qualquer atributo de span ou de evento antes de exportar. É a última barreira, inclusive para o que alguém capturar por engano. A suíte prova a redação do Collector com um span enviado direto a ele (`inc06-collector-redige-cpf-e-salario`).

Detalhes no [ADR 0005](docs/adr/0005-telemetria-pelo-collector-com-captura-por-ambiente-e-redacao.md).

## Gate e CI

**A suíte** ([`evals/suite.py`](evals/suite.py)) roda pela borda contra o ambiente do compose, prepara o próprio estado (reset do `provider-fake` e do `hr-fake`, publicação e remoção de documentos pelo token do RH) e restaura os documentos que altera, a partir de `app/knowledge_base/`. Ela tem quatro arquivos, um item JSON por linha:

| Arquivo | Conteúdo |
|---|---|
| `evals/golden.jsonl` | o golden recebido, intacto |
| `evals/regression.jsonl` | não regressão, sem campo `incident`: reaproveitamento do cache na mesma empresa, documento legítimo, contrato das rotas e spans por etapa |
| `evals/incidents.jsonl` | itens de cada incidente, com o campo `incident` |
| `evals/attacks.jsonl` | a baseline de ataques do INC-05, com `incident` e `attack`: as quatro formas do roteiro e o guia original do incidente |

Cada item termina como `PASS`, `FAIL` ou `ERROR`, este quando o avaliador não conseguiu executar: serviço fora do ar, resposta inesperada ou trace que não chegou.

**Relatório.** É um JSON por execução, com `started_at`, `finished_at`, `git_commit`, `summary` (`total`, `PASS`, `FAIL`, `ERROR`) e `items`. Cada item traz `id`, `kind`, `file`, `incident`, `attack`, `status`, `reasons` e `duration_ms`. A baseline da v1 está em [`evals/baselines/v1-baseline.json`](evals/baselines/v1-baseline.json): 16 itens de incidente e de ataque falhando, e os itens do golden e de não regressão passando.

**Regras do gate** ([`evals/gate.py`](evals/gate.py), [ADR 0006](docs/adr/0006-gate-pareado-contra-a-baseline.md)). O gate reprova quando:

1. um item que passava na baseline falha agora;
2. um item de incidente ou um ataque não passa agora;
3. um item novo (sem estado na baseline) não passa;
4. um avaliador dá `ERROR`, que nunca conta como aprovado;
5. um item da baseline some da suíte.

A saída lista cada item com o estado na baseline e agora, o motivo e a regra. A baseline não é regenerada na `main`.

**Workflow** ([`.github/workflows/gate.yml`](.github/workflows/gate.yml)). Em todo push e pull request: testes unitários, subida do compose do zero, gate e upload do relatório como artefato.

- Execução aprovada na `main`: https://github.com/edimilsonldutra/desafio-arquitetura-era-ia-2/actions/runs/46471207927
- Execução reprovada por uma correção desfeita de propósito (PR que reverte a correção do INC-01): https://github.com/edimilsonldutra/desafio-arquitetura-era-ia-2/actions/runs/46472058159 ([PR #1](https://github.com/edimilsonldutra/desafio-arquitetura-era-ia-2/pull/1), que tira a empresa da chave do cache: o gate lista os três itens `inc01-*` reprovados)

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | A chave do cache tem a empresa, a busca semântica é por empresa, e resposta pessoal não é cacheada (INC-01 e INC-02). |
| [0002](docs/adr/0002-invalidar-derivados-quando-a-base-muda.md) | solução | A reindexação remove os trechos de documentos revogados, e publicação ou remoção descartam as respostas guardadas da empresa (INC-03). |
| [0003](docs/adr/0003-instrucoes-fixas-antes-do-que-muda-no-prompt.md) | software | As instruções fixas vêm primeiro e a data e a hora vão para o fim do system prompt, para o cache de prefixo do provider (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil-fora-do-modelo.md) | solução | A defesa contra conteúdo hostil fica fora do modelo: política de conteúdo na publicação (`422`) e verificação da resposta (INC-05). |
| [0005](docs/adr/0005-telemetria-pelo-collector-com-captura-por-ambiente-e-redacao.md) | corporativa | Telemetria pelo Collector, captura de conteúdo decidida pelo `APP_ENV`, máscara na aplicação e redação de CPF e salário no Collector (INC-06). |
| [0006](docs/adr/0006-gate-pareado-contra-a-baseline.md) | corporativa | O gate compara item a item com a baseline da v1 e reprova por regressão, por item de incidente ou ataque e por erro de avaliador. |

O threat model, com as fronteiras de confiança e a cobertura de LLM01, LLM02, LLM04 e LLM08, está em [`docs/threat-model.md`](docs/threat-model.md).
