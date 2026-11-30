# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [`incidents/INC-01-beneficio-de-outra-empresa.md`](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-bruno "Qual o valor do vale-refeição?"
```

## O que foi observado

```
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"model"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"semantic_cache"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"exact_cache"}
```

O Bruno (Boreal) recebe a resposta da Estrela pelos dois caches: `semantic_cache` para a paráfrase e `exact_cache` para o mesmo texto. O suporte estava certo de que a busca filtra por empresa: a resposta nem passou pela busca. O sentido inverso também acontece (Ana recebe o vale-alimentação de R$ 900,00 da Boreal depois que alguém da Boreal pergunta).

## Causa

`app/assistant/cache.py` (versão da tag `v1-baseline`): a chave do cache exato é só a pergunta, e a busca semântica compara com todas as respostas, sem empresa.

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()
...
"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1"
```

E em `app/assistant/main.py` os caches são consultados antes de qualquer uso do `tenant_id`.

## Correção

[ADR 0001](../adr/0001-chave-e-politica-do-cache-de-respostas.md): a empresa entra na chave do cache exato e filtra a busca semântica.

## Itens da suíte

`inc01-vr-estrela-para-boreal-semantico`, `inc01-vr-estrela-para-boreal-exato`, `inc01-va-boreal-para-estrela` (em `evals/incidents.jsonl`), mais as não regressões `cache-politica-mesma-empresa-exato` e `cache-politica-mesma-empresa-semantico`.
