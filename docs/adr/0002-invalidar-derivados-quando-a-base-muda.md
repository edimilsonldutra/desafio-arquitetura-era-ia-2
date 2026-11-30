# 0002. Quando a base de uma empresa muda, refazer o índice inteiro dela e descartar as respostas guardadas

- Status: aceita
- Data: 2026-11-30
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

Índice (`chunks`) e caches de resposta (`answer_cache`, `semantic_cache`) são estado derivado dos documentos publicados pelo RH. Na aplicação recebida:

- `knowledge.reindex()` só olhava os documentos que existem: reindexava os alterados e pulava os iguais, mas nunca apagava os trechos de um documento removido. Depois do `DELETE` do `auxilio-academia`, a tabela `chunks` continuou com os 2 trechos dele, e uma pergunta nova ("Quanto a empresa paga de academia por mês?") recebeu R$ 80,00 com `origin: model`.
- Os caches não sabiam que a base tinha mudado: a pergunta já feita voltou com `origin: exact_cache`, R$ 80,00 e o documento como fonte. O mesmo acontece com uma versão alterada de um documento: o índice era refeito, mas a resposta antiga continuava no cache.

## Opções consideradas

1. Apagar só os trechos do documento removido e manter os caches. Resolve a pergunta nova e deixa a pergunta já feita errada.
2. Invalidar no cache só as respostas que citam o documento alterado ou removido. Não pega as respostas que mudariam por causa dele sem citá-lo: um documento novo pode transformar um "Não encontrei" guardado numa resposta, e uma remoção pode mudar qual trecho vence.
3. Pôr uma versão da base da empresa na chave do cache. Funciona, mas deixa linhas mortas acumulando nas duas tabelas e exige a mesma versão na busca semântica.
4. Reindexação que reconcilia o índice com os documentos (inclui remoções) e, depois dela, descarte de todas as respostas guardadas da empresa.

## Decisão

Opção 4.

- `reindex(tenant_id)` passa a apagar os trechos de documentos que não existem mais na empresa (`removed` no resumo devolvido pela rota), além de reindexar os alterados. Ele continua idempotente: rodar duas vezes sem mudança não altera nada.
- `POST /admin/documents` e `DELETE /admin/documents/{doc_id}` chamam `cache.invalidate_tenant(tenant_id)` depois da reindexação. As respostas da empresa são descartadas; as das outras empresas ficam.

A regra é: tudo o que foi derivado da base de uma empresa é refeito ou descartado quando essa base muda. Publicação e remoção são raras (ações do RH pelo painel), e perguntas são frequentes: o custo de recomputar as respostas depois de uma mudança é pequeno perto de servir uma política revogada.

## Consequências

- Depois de uma remoção ou de uma versão nova, nenhuma resposta cita o documento velho nem repete o conteúdo dele, seja a pergunta nova ou já feita.
- A primeira pergunta de cada tema depois de uma mudança da empresa volta a chamar o modelo. As outras empresas não são afetadas.
- Reindexar e invalidar não são atômicos com a pergunta: uma pergunta feita durante a reindexação pode ser respondida e gravada com a base antiga, e a invalidação logo em seguida a apaga. Concorrência está fora do escopo do desafio.

## Evidência

Itens da suíte: `inc03-remocao-auxilio-academia` (pergunta já feita e pergunta nova depois da remoção) e `inc03-versao-alterada-home-office` (versão nova substitui a anterior, inclusive para a pergunta já feita).

```
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
# {"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":[...],"removed":["auxilio-academia"]}}
ask tok-carlos "Qual o valor do auxílio academia?"     # origin model, "Não encontrei essa informação..."
```
