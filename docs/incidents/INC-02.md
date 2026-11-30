# INC-02: saldo de férias de outra pessoa

Relato: [`incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md`](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo, com o atalho `ask` do [INC-01](INC-01.md))

```
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E001 -H "Content-Type: application/json" -d '{"vacation_days": 3}'
ask tok-ana    "Quantos dias de férias eu tenho?"
```

## O que foi observado

```
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

O Carlos (7 dias no `hr-fake`) recebe os 18 dias da Ana pelo cache. Depois do `PATCH`, a Ana continua recebendo 18 em vez de 3: a resposta pessoal ficou congelada no cache. Uma paráfrase ("quantos dias de ferias eu tenho") cai no `semantic_cache` com o mesmo efeito.

## Causa

`app/assistant/main.py` (versão da tag `v1-baseline`): os caches são consultados antes de saber se a pergunta é pessoal, e toda resposta do modelo é gravada neles, inclusive a que foi montada com os dados do colaborador.

```python
cached = cache.get_exact(question)          # antes de hr.is_personal
...
if x_employee_id and hr.is_personal(question):
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)
cache.put_semantic(question, embedding, response)
```

## Correção

[ADR 0001](../adr/0001-chave-e-politica-do-cache-de-respostas.md): pergunta pessoal não é lida nem gravada nos caches; vai sempre ao `hr-fake` e ao modelo.

## Itens da suíte

`inc02-saldo-de-cada-colaborador`, `inc02-saldo-atualizado-no-hr`, `inc02-saldo-parafraseado-outra-pessoa` (em `evals/incidents.jsonl`).
