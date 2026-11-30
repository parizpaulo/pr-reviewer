# Auto-approve de PR sem achados

## Intenção

Quando o review automático não encontra nenhuma issue, o daemon aprova o PR em vez de só comentar.

## Objetivo

- O review que hoje sai com `messages.ALL_GOOD` (zero comentários inline e zero itens no corpo) passa a sair com `event=APPROVE`.

## Fora do escopo

- A interface (`pr_reviewer/ui/`, `web/`) não aprova nada.
- Não existe `REQUEST_CHANGES`.

## Anti-objetivos

- Aprovar um PR que ainda tem achado pendente de review anterior.
- Aprovar quando há qualquer achado, inclusive `PRE-EXISTENTE` ou comentário geral.

## Abordagens

1. **APPROVE quando o review está limpo, com travas (escolhida).** Só aprova quando não há achado, nenhuma thread aberta pela conta do daemon está sem resolver, o autor do PR não é a conta do daemon e `auto_approve = true`.
2. APPROVE quando o review está limpo, sem checar threads. É mais simples, mas um re-review só olha o diff novo e aprovaria um PR com `BLOQUEIA` antigo ainda aberto.
3. APPROVE também quando só há `PRE-EXISTENTE`. Contraria o pedido de aprovar só com "nenhuma issue".

## Decisões

- Gatilho: o plano termina sem nenhum comentário inline e sem nenhum item no corpo.
- Thread não resolvida cuja raiz é da conta `github_user` impede o approve, e o review sai `COMMENT` com `ALL_GOOD`. A consulta usa a mesma query GraphQL de `gh.py` (`reviewThreads`).
- Se o autor do PR for `github_user`, sai `COMMENT`, porque o GitHub recusa o approve do próprio PR.
- A chave `auto_approve` em `config.toml` tem padrão `false`.
- No `--dry-run`, o payload com o `event` decidido só é gravado em arquivo.

## Decisões do implementador

- Se a consulta de threads falhar (`GhError`), o review sai `COMMENT`, por segurança.
- O log registra o motivo quando o approve não acontece.
- Testes em `tests/` mockam o `gh`.
- O README atualiza a regra "Um review só".
- O `config.example.toml` ganha a chave nova.
