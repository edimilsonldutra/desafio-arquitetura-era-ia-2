# 0006. Gate de qualidade pareado contra a baseline da v1, local e no CI

- Status: aceita
- Data: 2026-11-30
- Nível: corporativa

## Contexto

Os seis incidentes responderam `200`: nenhum monitor de erro os veria. Um gate por média ("reprovar abaixo de 0,80") também não: a média pode subir enquanto um item crítico quebra, e ele não diz o que piorou. E um avaliador que não consegue rodar (serviço fora do ar, trace que não chega) não pode virar aprovação silenciosa.

## Opções consideradas

1. Limiar de média da suíte.
2. Exigir que todos os itens passem, sem baseline. Não distingue o que já falhava do que regrediu, nem protege o que a v1 fazia certo.
3. Comparação pareada item a item com a baseline da aplicação recebida, com regras explícitas para item de incidente, item novo e erro de avaliador.

## Decisão

Opção 3, em `evals/gate.py`, rodando com `python3 evals/gate.py` localmente e no workflow `.github/workflows/gate.yml` em todo push e pull request. O gate reprova (código de saída 1) quando:

1. um item que passava na baseline não passa agora (regressão);
2. um item de incidente (campo `incident`) ou um ataque não passa agora, qualquer que fosse o estado na baseline;
3. um item que não existe na baseline (acrescentado depois da tag) não passa;
4. um avaliador não conseguiu executar (`ERROR`): ERROR nunca conta como aprovado;
5. um item da baseline sumiu da suíte.

A baseline (`evals/baselines/v1-baseline.json`) foi gerada no commit da tag `v1-baseline`, com `app/` idêntico ao do repositório base e a partir de um ambiente limpo, e não é regenerada na `main`. A suíte usa só a biblioteca padrão do Python e roda no host, pela borda, contra o ambiente do compose, sem chave paga nem serviço externo.

## Consequências

- A saída lista cada item com o estado na baseline e agora, o motivo e a regra que reprovou.
- Itens não ligados a incidente que já falhavam na baseline e continuam falhando aparecem como `WARN` e não reprovam: a régua é não piorar o que a v1 fazia.
- Rodar o gate exige o ambiente recém-subido (`docker compose down -v`), porque a suíte prepara o próprio estado mas não tem rota para limpar o banco da aplicação.
- O CI sobe o compose inteiro a cada push: cerca de 3 a 5 minutos por execução.

## Evidência

- Na `main`, a partir de um ambiente limpo: `gate: APROVADO`.
- Com `git checkout --no-overlay v1-baseline -- app`: `gate: REPROVADO`, listando os itens de incidente e os ataques com o motivo.
- Com `docker compose stop app`: `gate: REPROVADO (... por erro de avaliador)`, todos os itens em `ERROR` com "a borda respondeu 502 em /health".
- Os links das execuções do workflow (uma aprovada na `main` e uma reprovada por uma correção desfeita de propósito) estão no README.
