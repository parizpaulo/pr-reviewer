---
title: Util de domínio fora de um context
severity: BLOQUEIA
repos: greenn-adm, new-checkout
paths: src/*, app/*
reference: eng-docs front-end/architecture/folder-structure.md, Regra 7 (Shared vs context-scoped); front-end/decisions/0001-organizacao-por-context.md
---
Arquivo novo de util, composable, tipo, helper ou constante que conhece regra de negócio de um domínio (oferta, produto, checkout, pagamento, assinatura, cartão, trial etc.) tem que ficar dentro de `src/context/<dominio>/` (ou `app/context/<dominio>/` no Nuxt). Só fica em `shared/utils/` o que é genuinamente sem domínio, como `formatCurrency`.

Exemplo real: `src/utils/trialCreditCard.ts` no greenn-adm#2528 tem regra de cartão em oferta com trial e devia estar em `src/context/product-v2/utils/`, ao lado de `offerDto.utils.ts`.

A pasta `src/utils/` legada que já existe no repositório não é precedente: vale para arquivo novo ou movido no diff. Arquivo antigo que só foi editado não entra nesta regra.

No comentário do PR, aponte o context certo (o que já usa o util no diff) e peça para mover.
