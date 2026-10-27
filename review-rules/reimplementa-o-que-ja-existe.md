---
title: Reimplementa algo que já existe no repo
severity: BLOQUEIA
reference: eng-docs front-end/architecture/folder-structure.md (Regra 7: shared vs context-scoped); front-end/decisions/0001-organizacao-por-context.md
---
Antes de aceitar um context, schema, util, composable, service, constante ou tela nova, procure no repositório se já existe algo com a mesma função. Código novo que duplica o que existe gera duas fontes de verdade, que divergem com o tempo.

Reporte, em arquivo novo no diff:
- context novo que é paralelo a um existente do mesmo domínio (ex.: `src/context/auth-journey/` criado ao lado de `src/context/auth/`, que já tem schemas da jornada, do cadastro de cliente e do código de acesso);
- schema, util, constante ou bloco de lógica que já existe em `context/shared/`, em outro context ou em composable vizinho;
- fluxo ou tela que já existe com outra rota (ex.: um segundo cadastro de cliente quando já há `/cliente/registro`), sem justificativa no PR;
- justificativa do tipo "para evitar conflito com o arquivo X" para copiar em vez de importar.

Só reporte quando conseguir citar o caminho do que já existe. Abstração parecida mas com regra de negócio diferente não entra.

No comentário, cite o arquivo existente, o que dá para reusar e, se a duplicação já diverge, a divergência concreta.
