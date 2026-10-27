---
title: Validação de dado feita à mão em vez de schema Zod
severity: BLOQUEIA
repos: greenn-adm, new-checkout
reference: eng-docs front-end/architecture/composable-patterns.md (Tabela Resumo: validação com Zod); front-end/standards/form-validation.md
---
Validação de dado (campo de formulário, e-mail, senha, documento, telefone, payload de API) é feita com schema Zod. Antes de escrever um, procure o que já existe em `src/context/shared/schemas/` (ex.: `emailSchema`, `passwordSchema`) e em `src/context/<dominio>/schemas/`, e reuse ou estenda.

Reporte, em código novo ou alterado no diff:
- regex própria para formato que já tem schema ou constante (`EMAIL_PATTERN` local quando existe `emailSchema`/`EMAIL_REGEX`);
- função util que reimplementa uma regra de validação já existente (`isStrongPassword`, `isValidEmail`, `isValidCpf`), principalmente quando diverge dela (limite, caractere aceito, trim);
- composable ou componente validando valor com `if` e regex em vez de `schema.safeParse` ou `useForm` com `toTypedSchema`;
- duas funções com o mesmo nome e regras diferentes no mesmo fluxo.

Exemplo real: no greenn-adm#2495, `src/context/auth-journey/utils/isStrongRegisterPassword.ts` refaz a regra de `passwordSchema` sem o limite de 50 caracteres (senha de 51+ passa no front e o back recusa), e `useBuyerMachine.ts` tem um `EMAIL_PATTERN` mais frouxo que o `EMAIL_REGEX` compartilhado.

No comentário, cite o schema existente que deveria ser usado e a divergência concreta, se houver.
