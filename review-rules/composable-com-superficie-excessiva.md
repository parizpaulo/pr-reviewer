---
title: Composable que exporta e expõe mais que o necessário
severity: AJUSTA
repos: greenn-adm, new-checkout
reference: eng-docs front-end/architecture/composable-patterns.md (Regra 2: exponha somente o necessário; Regra 5: composable vs utilitário; Separação Form State vs Submission)
---
Composable novo expõe só o que o consumidor usa e tem uma responsabilidade. O eng-docs não define limite de linhas, então tamanho sozinho não é achado; os sintomas abaixo são.

Reporte, em composable novo ou com mudança grande no diff:
- `export` de constante, type ou interface que só é usado dentro do próprio arquivo (confira com busca no repo; uso em teste conta como uso);
- constante exportada que repete o valor de outra já declarada em composable vizinho (ex.: `MAX_CODE_ATTEMPTS`, `RESEND_COOLDOWN_SECONDS`) em vez de vir de um lugar só;
- funções retornadas que só repassam para outra (`chooseLogin() { goTo("login") }`, uma por destino): prefira uma ação tipada (`choose(option)`) ou exponha o dado derivado;
- estado bruto retornado quando o consumidor só lê um derivado dele (expor o objeto inteiro em vez de um `computed`);
- função pura (`isRecord`, `httpStatus`, formatação) declarada dentro do composable: vai para `utils/`;
- bloco com estado e timer copiado de outro composable (cooldown, polling, contador): extraia um composable compartilhado;
- navegação, validação, chamadas de API e timers misturados num composable só.

Exemplo real: `src/context/auth-journey/composables/useBuyerMachine.ts` no greenn-adm#2495 (~430 linhas, 26 membros no retorno, `BUYER_SCREENS`/`BuyerScreen`/`BuyerMachineDeps` exportados sem uso externo, cooldown copiado de `useLoginMachine` e `useRegisterMachine`).

No comentário, liste o que deixa de ser exportado e o que pode ser extraído.
