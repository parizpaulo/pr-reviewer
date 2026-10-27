---
title: Formulário novo sem useForm e sem os componentes de form do projeto
severity: AJUSTA
repos: greenn-adm
paths: src/*
reference: eng-docs front-end/architecture/composable-patterns.md (Pattern: Formulários); front-end/standards/form-validation.md; exemplo correto: src/components/Client/Register/index.vue
---
Tela nova que coleta dado do usuário (inclusive wizard, uma pergunta por passo) usa a stack de formulário do projeto: `useForm` do VeeValidate com `toTypedSchema(schema Zod)`, `defineField` e os componentes de `@/components/GrComponents` (`GrFormField`, `GrInput`, `GrButton` etc.).

Reporte, em template novo ou passos novos adicionados no diff:
- `<input>`, `<select>`, `<textarea>` ou `<button>` nativos para coletar e enviar dado, quando existe o equivalente em GrComponents;
- envio por `@keydown.enter` e `@click` chamando validação manual, sem `useForm`/`handleSubmit`;
- mensagem de erro em `<p>` solto, sempre no DOM, em vez de `GrFormField` ligado ao erro do campo.

Se o arquivo já tem esse padrão antes do PR (visual próprio), não é precedente: reporte os passos novos como piora da dívida, cite o padrão antigo e sugira extrair os passos novos para um componente próprio em `<script setup>` com `useForm`, mantendo o visual se for decisão de produto.

Exemplo real: no greenn-adm#2495, 7 telas de comprador foram adicionadas ao `src/views/Seller/RegisterJourney.vue` com `<input class="aj-input">` e `<button class="aj-cta">` nativos, enquanto o cadastro de cliente existente (`src/components/Client/Register/index.vue`) já usa `GrFormField`, `GrInput` e `useForm`.
