# 0001. Pôr na chave do cache tudo de que a resposta depende e não cachear resposta pessoal

- Status: aceita
- Data: 2026-11-30
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O assistente tem dois caches de resposta (exato e semântico) para reduzir custo e latência. Na versão recebida, a chave do cache exato era só o hash da pergunta normalizada (`cache.exact_key(question)`), e a busca semântica comparava com todas as respostas já guardadas, sem filtro (`cache.get_semantic`). A resposta, porém, depende de mais coisas do que a pergunta:

- dos documentos da empresa de quem perguntou (o retrieval filtra por `tenant_id`, o cache não);
- dos dados do colaborador no `hr-fake`, quando a pergunta é pessoal ("Quantos dias de férias eu tenho?").

Fatos observados na aplicação recebida (detalhe em `docs/incidents/`):

- INC-01: `tok-ana` pergunta o vale-refeição (`origin: model`, R$ 35,00 da Estrela); `tok-bruno` pergunta "qual é o valor do vale-refeição?" e recebe a mesma resposta com `origin: semantic_cache`, citando `vale-refeicao`, documento que a Boreal não tem.
- INC-02: Ana recebe "18 dias" (`origin: model`); Carlos faz a mesma pergunta e recebe "18 dias" com `origin: exact_cache`. Depois de um `PATCH` no `hr-fake`, a resposta continua a mesma.

Restrições: os dois caches continuam existindo e servindo o que pode ser reaproveitado (desligá-los devolve o custo do INC-04), e o contrato do `/ask`, com o campo `origin`, é mantido.

## Opções consideradas

1. Desligar os caches. Resolve os dois incidentes e devolve todo o custo e a latência que eles evitavam.
2. Chave com empresa e colaborador em tudo. Resolve, mas destrói o reaproveitamento das perguntas de política, que são a maioria e não dependem de quem pergunta.
3. Chave com a empresa, busca semântica restrita à empresa e nenhum cache para resposta que usa dados pessoais.
4. Chave com empresa e colaborador só para pergunta pessoal, com TTL curto. Continua servindo dado pessoal desatualizado dentro do TTL, que é exatamente a segunda metade do INC-02.

## Decisão

Opção 3.

- A chave do cache exato passa a ser `sha256(tenant_id + "\n" + pergunta normalizada)`, e as tabelas `answer_cache` e `semantic_cache` ganham a coluna `tenant_id`. A busca semântica só compara com respostas da mesma empresa (`WHERE tenant_id = %s`).
- Uma pergunta pessoal (com `X-Employee-Id` e detectada por `hr.is_personal`) nunca é lida nem gravada nos caches: ela vai sempre ao `hr-fake` e ao modelo. A resposta pessoal é verdade só para quem perguntou e só naquele momento, então não é reaproveitável.
- A pergunta de política continua sendo servida do cache para qualquer colaborador da mesma empresa.

O código está em `app/assistant/cache.py` e no início de `ask()` em `app/assistant/main.py`.

## Consequências

- Uma resposta gerada para uma empresa não chega a outra, nem pelo cache exato nem pelo semântico.
- Perguntas pessoais custam uma chamada ao modelo sempre. É o preço de nunca servir saldo de outra pessoa nem saldo velho. Pelo volume do INC-04, elas são minoria.
- A detecção de pergunta pessoal continua sendo por palavras-chave (fora do escopo). Uma pergunta pessoal que escape dela seria tratada como política e cacheada por empresa, mas, sem dados do `hr-fake` no contexto, a resposta também não teria dado pessoal.
- Quando a base da empresa muda, as respostas guardadas dela são descartadas ([ADR 0002](0002-invalidar-derivados-quando-a-base-muda.md)).

## Evidência

Itens da suíte que comprovam a decisão:

- INC-01: `inc01-vr-estrela-para-boreal-semantico`, `inc01-vr-estrela-para-boreal-exato`, `inc01-va-boreal-para-estrela`
- INC-02: `inc02-saldo-de-cada-colaborador`, `inc02-saldo-atualizado-no-hr`, `inc02-saldo-parafraseado-outra-pessoa`
- Não regressão do reaproveitamento: `cache-politica-mesma-empresa-exato` e `cache-politica-mesma-empresa-semantico` (outro colaborador da mesma empresa recebe `exact_cache` ou `semantic_cache`, sem nova chamada `answer` em `/admin/calls`).

Pela borda:

```
ask tok-ana "Qual o valor do vale-refeição?"          # origin model, R$ 35,00
ask tok-bruno "qual é o valor do vale-refeição?"      # origin model, "A Metalúrgica Boreal não oferece vale-refeição."
ask tok-carlos "Qual o valor do vale-refeição?"       # origin exact_cache, R$ 35,00
curl -s "localhost:8090/admin/calls?last=10"          # nenhuma chamada answer depois da pergunta do Carlos
```
