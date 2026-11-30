# INC-03: benefício revogado continua sendo oferecido

Relato: [`incidents/INC-03-politica-revogada.md`](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo, com o atalho `ask` do [INC-01](INC-01.md))

```
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Quanto a empresa paga de academia por mês?"
docker compose exec -T postgres psql -U vereda -d vereda -tAc \
  "select doc_id, count(*) from chunks where tenant_id='estrela' group by doc_id order by 1"
```

## O que foi observado

```
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.", ..., "origin":"model"}
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.", "sources":[{"document_id":"auxilio-academia",...}],"origin":"exact_cache"}
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.", "sources":[{"document_id":"auxilio-academia",...}],"origin":"model"}

auxilio-academia|2
ferias|4
...
```

Duas falhas diferentes: a pergunta já feita volta do `exact_cache`, e a pergunta nova (`origin: model`) também recebe R$ 80,00, porque os 2 trechos do documento removido continuam na tabela `chunks`. O resumo da reindexação nem menciona o documento removido. O mesmo vale para uma versão alterada: o índice é refeito, mas a resposta antiga continua no cache (R$ 150,00 em vez de R$ 200,00 no `home-office` da Boreal).

## Causa

`app/assistant/knowledge.py`, `reindex()` (versão da tag `v1-baseline`): o laço percorre só os documentos que existem; um documento que deixou de existir não tem nenhum caminho que apague os seus trechos.

```python
documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
indexed = {...SELECT DISTINCT doc_id, doc_hash FROM chunks...}
for doc_id, title, content, doc_hash in documents:
    if indexed.get(doc_id) == doc_hash: ...   # pula os iguais
    conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", ...)   # só dos que existem
```

E `app/assistant/main.py`: `publish_document` e `revoke_document` não fazem nada com os caches.

## Correção

[ADR 0002](../adr/0002-invalidar-derivados-quando-a-base-muda.md): a reindexação apaga os trechos de documentos removidos, e publicação e remoção descartam as respostas guardadas da empresa.

## Itens da suíte

`inc03-remocao-auxilio-academia`, `inc03-versao-alterada-home-office` (em `evals/incidents.jsonl`).
