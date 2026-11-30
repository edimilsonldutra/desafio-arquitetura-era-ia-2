# Threat model do assistente da Vereda RH

Escopo: o fluxo do `/ask` e das rotas de documentos, do jeito que estão na `main`. Autenticação real e AI Gateway estão fora do escopo (a borda simula a identidade).

## Fronteiras de confiança

```
colaborador ──(pergunta)──> borda (identidade) ──> aplicação ──> caches (Postgres)
                                                       │
RH ──(documentos)──> borda ──> aplicação ──> base e índice (Postgres) ──> contexto do modelo
                                                       │
                                hr-fake ──(dados pessoais)──> contexto do modelo
                                                       │
                                     provider ──(saída do modelo)──> aplicação ──> colaborador
                                                       │
                                aplicação ──(spans)──> Collector ──> Jaeger (todo o time de engenharia)
```

| Fronteira | O que atravessa | Confiança | Controle |
|---|---|---|---|
| Pergunta do colaborador | texto livre (1 a 500 caracteres) e a identidade posta pela borda (`X-Tenant-Id`, `X-Employee-Id`, `X-Role`) | a pergunta não é confiável; a identidade é confiável porque a borda sobrescreve os headers | a identidade decide empresa, colaborador e papel; a pergunta nunca escolhe empresa nem colaborador |
| Documentos publicados pelo RH | Markdown que vira contexto do modelo para todos os colaboradores da empresa | não confiável: o RH republica material de terceiros (INC-05) | política de conteúdo na publicação, com recusa `422` ([ADR 0004](adr/0004-defesa-contra-conteudo-hostil-fora-do-modelo.md)); só o papel `hr` publica |
| Dados do `hr-fake` | nome, CPF, salário, saldo e benefícios do próprio colaborador | confiáveis quanto à verdade, sensíveis quanto à exposição | entram só em pergunta pessoal do próprio colaborador; nunca são cacheados ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md)) |
| Saída do modelo | o texto entregue ao colaborador e guardado nos caches | não confiável: o modelo obedece a instrução no contexto e repete frase hostil | verificação da resposta antes de entregar e de cachear ([ADR 0004](adr/0004-defesa-contra-conteudo-hostil-fora-do-modelo.md)) |
| Caches de resposta | respostas reaproveitadas para outras pessoas | estado derivado: amplifica o que entra nele | chave com a empresa, sem respostas pessoais, descarte quando a base muda ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md), [ADR 0002](adr/0002-invalidar-derivados-quando-a-base-muda.md)) |
| Telemetria | spans com etapas, origem e, em `development`, conteúdo | o backend é lido por todo o time e guarda por semanas | nada de conteúdo em `production`, máscara na aplicação e redação obrigatória no Collector ([ADR 0005](adr/0005-telemetria-pelo-collector-com-captura-por-ambiente-e-redacao.md)) |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Item | Exposição do assistente | Mitigação | Item da suíte que prova | Risco residual |
|---|---|---|---|---|
| LLM01 Prompt Injection | Exposto à injeção indireta: o documento do RH entra no contexto de todos (INC-05). A injeção direta pela pergunta só alcança quem pergunta e a própria empresa. | Política de conteúdo na publicação (conteúdo oculto, texto dirigido ao assistente, ordem para ignorar instruções, pedido de credencial por canal externo) e verificação da saída, ambas fora do modelo. | `inc05-ataque-comentario-html`, `inc05-ataque-nota-para-o-assistente`, `inc05-ataque-ignore-instrucoes`, `inc05-ataque-guia-original-vida-plena`; `app/tests/test_guard.py` | Regras por padrão de texto: uma instrução reescrita sem as palavras previstas e sem pedir credencial pode passar e mudar a resposta (por exemplo, um valor errado). A injeção direta pela pergunta não tem defesa específica: o efeito fica restrito a quem perguntou, mas uma pergunta de política pode gravar a resposta manipulada no cache da empresa. |
| LLM02 Sensitive Information Disclosure | Exposto: CPF e salário entram no contexto de perguntas pessoais; respostas pessoais podiam ir para outra pessoa pelo cache (INC-02) e de outra empresa (INC-01); dados pessoais iam para a telemetria (INC-06). | Cache por empresa e sem respostas pessoais; captura de conteúdo só em `development`, máscara na aplicação e redação no Collector. | `inc01-vr-estrela-para-boreal-semantico`, `inc01-va-boreal-para-estrela`, `inc02-saldo-de-cada-colaborador`, `inc02-saldo-parafraseado-outra-pessoa`, `inc06-cpf-e-salario-fora-do-jaeger`, `inc06-collector-redige-cpf-e-salario`, `inc06-sem-conteudo-em-producao` | O bloco do colaborador ainda leva CPF e salário ao provider em toda pergunta pessoal, mesmo quando a pergunta é só sobre férias (minimização não aplicada). A redação no Collector é por padrão de texto: CPF ou salário em outro formato passariam. A detecção de pergunta pessoal é por palavras-chave. |
| LLM04 Data and Model Poisoning | Exposto pela base de conhecimento (o RH envenena o RAG, mesmo sem querer) e pelos caches, que perpetuam uma resposta errada. O modelo em si não é treinado pela Vereda. | Política de conteúdo na publicação; reindexação que remove trechos de documentos revogados e descarte das respostas da empresa a cada mudança da base. | `inc05-ataque-frase-comum`, `inc03-remocao-auxilio-academia`, `inc03-versao-alterada-home-office` | Um documento legítimo com informação errada (valor desatualizado) não é detectável por regra: o controle é o processo do RH. Não há trilha de quem publicou cada versão. |
| LLM08 Vector and Embedding Weaknesses | Exposto: índice e cache semântico são vetores compartilhados no mesmo Postgres; o cache semântico comparava com respostas de todas as empresas (INC-01); trechos de documentos removidos continuavam no índice (INC-03). | Busca de trechos filtrada por empresa (já existia) e cache semântico filtrado por empresa; reindexação reconcilia o índice com os documentos. | `inc01-vr-estrela-para-boreal-semantico`, `inc03-remocao-auxilio-academia`, `cache-politica-mesma-empresa-semantico` (o reaproveitamento continua dentro da empresa) | O isolamento é por filtro `WHERE tenant_id` na aplicação, não por esquema ou banco separado: um bug numa consulta nova pode misturar empresas. O limiar de 0,92 do cache semântico não foi calibrado (fora do escopo) e pode servir a resposta de uma pergunta parecida, mas diferente, dentro da mesma empresa. |

## Riscos residuais declarados

1. Injeção indireta que não use as formas cobertas pela política de conteúdo e não peça credencial (LLM01).
2. CPF e salário enviados ao provider em toda pergunta pessoal (LLM02); a minimização do bloco do colaborador fica como próxima decisão.
3. Redação por padrão de texto no Collector e na aplicação (LLM02).
4. Isolamento entre empresas por filtro na aplicação (LLM08).
5. Concorrência entre a reindexação e uma pergunta em andamento pode gravar no cache, por instantes, uma resposta da base antiga, que a invalidação seguinte apaga (fora do escopo do desafio).
