---
title: Arquivo *.api.ts fora do padrão do repo
severity: AJUSTA
repos: greenn-adm
paths: src/context/*
reference: src/context/product-v2/api/link.api.ts (padrão de referência); eng-docs front-end/architecture/composable-patterns.md (Separação Form State vs Submission)
---
Um `*.api.ts` dentro de `src/context/<dominio>/api/` é uma camada fina sobre um service. Siga o formato de `src/context/product-v2/api/link.api.ts`:
- o service (`class XService extends Rest` com `static resource`) mora em `src/services/resources/XService.js` e o api.ts só faz `XService.build()`;
- um recurso (endpoint) por arquivo, com o nome do arquivo igual ao recurso;
- cada função exportada faz `requestSchema.parse(dto)`, chama o service, faz `responseSchema.parse(response)` e, no `catch`, `logError("<arquivo>.api.<funcao>.failed", error)` seguido de `throw`;
- os schemas Zod ficam em `src/context/<dominio>/schemas/*.schemas.ts` e os tipos saem de `z.infer`.

Reporte, só em arquivo novo ou reescrito no diff:
- `class ... extends Rest` declarada dentro do api.ts;
- um api.ts que fala com vários endpoints ou services diferentes;
- type guards, `isRecord`, `unwrap*` e checagens `typeof` escritos à mão para validar request ou response, no lugar de schema Zod;
- funções auxiliares privadas que só existem para validar ou normalizar o payload.

Exemplo real: `src/context/auth-journey/api/buyerLookup.api.ts` no greenn-adm#2495 declara `BuyerLookupService extends Rest`, fala com 4 endpoints e tem 8 funções de validação manual.

No comentário, aponte o que vai para `src/services/resources/`, o que vira schema e como dividir os arquivos por recurso.
