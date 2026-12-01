# pr-reviewer

Review automático de PR no estilo CodeRabbit, rodando na máquina local. Alguém da allowlist comenta `@parizpaulo review` no PR e o daemon:

1. detecta o comentário por polling (`gh api .../issues/comments?since=...`)
2. reage 👀 e cria um worktree no head do PR
3. roda `claude -p` com as skills `greenn-review` e `code-review-techfin`, consolida os achados e recebe JSON estruturado
4. valida cada comentário contra as linhas do diff e posta **um** review com comentários inline
5. troca 👀 por 🚀 (sucesso) ou 😕 (erro/pulado, com resposta curta)

Só Python 3.12 stdlib, `gh` autenticado e Claude Code. Sem pip.

## Uso

```bash
cp config.example.toml config.toml        # ajuste allowlist, repos e limites
python3 -m pr_reviewer status             # fila, reviews recentes, rate limit
python3 -m pr_reviewer once --dry-run     # um ciclo de poll, só loga
python3 -m pr_reviewer enqueue greenn-company/greenn-back 5467 --dry-run [--force]   # roda o Claude, salva payload em data/dry-run/
python3 -m pr_reviewer run                # daemon
python3 -m unittest discover -s tests -t .
```

No primeiro poll de cada repo o cursor começa em "agora": comentários antigos são ignorados. `reset-cursor [repo]` volta o cursor para agora.

## Interface

Review manual de qualquer PR configurado, com curadoria antes de publicar.

```bash
python3 -m pr_reviewer ui              # abre http://127.0.0.1:8787
python3 -m pr_reviewer ui --port 9000 --no-browser
```

Cole o link do PR, ajuste modelo, esforço e teto (vêm pré-preenchidos com o tier sugerido) e clique em **Revisar PR**. Os findings aparecem separados por situação, com severidade, skill de origem e link para a linha no diff. Você edita o texto, aprova ou descarta, e publica um por um.

| Regra | Comportamento |
|---|---|
| Nunca publica sozinha | o review só gera findings; nada vai para o GitHub sem clicar em **Publicar no PR** e confirmar no modal |
| Publicação um por um | cada finding vira um comentário avulso: inline na linha, se ela existe no diff, ou comentário geral citando `path:linha` |
| Só aprovado | finding pendente ou descartado não publica; publicado fica congelado e não publica duas vezes |
| Linha recusada | se o GitHub recusar a linha (422), o comentário vai como geral |
| Segurança do texto | antes de publicar, checa segredo e neutraliza `@menções` |
| Fora dos limites do daemon | reviews da interface não contam em `daily_reviews` nem em `daily_budget_usd` e não marcam o commit como revisado |
| Um por vez | só um review da interface roda por vez; teto máximo de US$ 10 por review |
| Mesmas proteções do Claude | ferramentas só de leitura, `SECRET_PATHS`, `UNSAFE_GIT_ARGS`, worktree próprio (`data/worktrees/ui-*`) |
| Acesso local | servidor só em `127.0.0.1`, token por sessão no header `X-PR-Reviewer-Token`, checagem de `Host`/`Origin` e CSP; outro site aberto no navegador não consegue disparar review nem publicar |
| Histórico | reviews e findings ficam nas tabelas `ui_reviews`/`ui_findings` do `state.db`; review interrompido por restart vira erro |
| Tokens | cada review guarda entrada, saída, cache lido e cache gravado (somados de todos os modelos usados); o total aparece no cabeçalho do review, com o detalhe ao passar o mouse |
| Aba Histórico | une os reviews automáticos (`@parizpaulo review`) e os da interface; filtra por período (hoje, 7, 30, 90 dias ou datas) e por origem; mostra quem pediu, modelo, comentários, tokens e custo |
| Review automático na interface | clicar num review automático (aba Histórico ou lista lateral) abre `#auto=<id>` só para leitura: comentários do relatório em `data/reports/`, link de cada um no PR, resultado (acerto, contestado, ignorado) e resposta do dev; não tem aprovar nem publicar |
| Aba Uso | no período escolhido: totais, devs que mais pedem review, projetos mais revisados e gasto por modelo (reviews, tokens e custo médio por review, para calibrar os tiers) |
| Aba Qualidade | gráficos em vez de tabelas: taxa de acerto em destaque com barra de acertos, erros e aguardando (acerto = código corrigido ou dev acatou na thread; erro = dev contestou ou PR fechou sem correção nem resposta); colunas empilhadas por semana do período (segunda-feira); card **Precisa de atenção** com skill cuja taxa de erro subiu 20 pontos ou mais contra as 4 semanas anteriores (3+ julgados em cada), skill que **sumiu** (3+ comentários antes e zero nas últimas 4 semanas) e dev que recebeu o mesmo tipo 3 vezes ou mais em 14 dias; acerto por skill, severidade, origem ou modelo; curadoria na interface com taxa de descarte = descartados / (descartados + publicados), pendentes fora da conta, por skill ou por semana; retornos por dev (quem respondeu ao comentário), expansível por tipo. Grupos com menos de 5 julgados ficam recolhidos. Só na aba, sem notificação e sem postar no PR. Bots não contam como dev |
| Aba Daemon | serviço, último poll, fila, review rodando, erros recentes, limites e gasto do dia, login do `gh`; botão de pausar e retomar; alertas aparecem no topo de todas as abas e na bolinha do menu |
| Notificações | o sino no canto superior direito mostra os pedidos de `@parizpaulo review` enfileirados pelo daemon, com status do job; pedido novo toca um som e abre um aviso; abrir o sino marca tudo como lido; somem depois de 3 dias |
| Resumo semanal | toda segunda depois das 8h o daemon gera o resumo da semana anterior, manda notificação do sistema e guarda na aba Uso; dá para gerar na hora |
| Configurações | engrenagem no topo: tema (sistema, claro, escuro), cor principal (presets ou qualquer cor); fica salvo no navegador |
| Animações | [Motion](https://motion.dev) 11.11.13 vendorizado em `web/vendor/` (MIT, sem CDN); sempre ligadas |

Animações com função, não enfeite:

| Momento | O que acontece |
|---|---|
| Trocar o tema | o novo tema se espalha em círculo a partir do botão clicado (View Transitions) |
| Escolher modelo, esforço, tema | o indicador desliza com mola até a opção escolhida |
| Aprovar | o mascote feliz carimba o card, que voa até o filtro "Aprovados", e o contador pula |
| Descartar | o mascote mentiroso carimba o card, que tomba e cai |
| Publicar | o botão mostra um indicador de carregamento enquanto publica; o mascote do modal vira cowboy quando sai |
| Review termina | anel verde no status e os findings entram em cascata |
| Mascote da tela inicial | segue o cursor com o olhar; clicar troca o humor por um instante |
| Logo | gira ao passar o mouse |

## Rodar em background

```bash
mkdir -p ~/.config/systemd/user
ln -sf ~/pr-reviewer/systemd/pr-reviewer.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now pr-reviewer
journalctl --user -u pr-reviewer -f
loginctl enable-linger "$USER"            # opcional: roda sem sessão aberta
```

## Regras

### Gatilho

| Regra | Comportamento | Configuração |
|---|---|---|
| Allowlist | comando de quem não está na lista é ignorado em silêncio | `allowlist` |
| Texto exato | só o comando sozinho dispara (espaços e maiúsculas ignorados); menção no meio de texto não dispara | `trigger` |
| Só conversa do PR | comentário em issue ou em linha de review não dispara review | — |
| Comentário processado uma vez | cada comentário dispara no máximo um job; editar o comentário não redispara | — |
| Histórico ignorado | no primeiro poll de cada repo o cursor começa em "agora" | `reset-cursor [repo]` |
| Máquina desligada | comandos feitos com o daemon parado são pegos no próximo poll | `poll_interval_seconds` |
| Repasse para o CodeRabbit | `@parizpaulo coderabbit review`, `approve` ou `pause` (ou `coderabbitai` no lugar de `coderabbit`) de alguém da allowlist faz a conta do Paulo comentar `@coderabbitai review`, `approve` ou `pause` no mesmo PR; não cria job, não conta nos limites e roda mesmo com o daemon pausado; se o GitHub recusar, tenta de novo no próximo poll | `[relays]` |
| Resolver thread do CodeRabbit | `@parizpaulo coderabbit resolve` (ou `coderabbitai resolve`) respondido dentro de uma thread de review aberta pelo CodeRabbit, por alguém da allowlist, faz a conta do Paulo dar "Resolve conversation" nela; thread de outro autor ou comando fora de resposta é ignorado; não cria job, não conta nos limites e roda mesmo com o daemon pausado; se o GitHub recusar, tenta de novo no próximo poll | `resolve_commands` |

### Limites

| Regra | Comportamento | Configuração |
|---|---|---|
| 1 review por SHA | mesmo head SHA já revisado: responde "Já revisado nesse commit" sem chamar o Claude | — |
| Cooldown por PR | novo review só depois do intervalo, mesmo com commit novo | `limits.cooldown_minutes` |
| Limite diário | execuções do Claude por dia, falhas incluídas | `limits.daily_reviews` |
| Orçamento diário | soma do custo das execuções do dia (falhas incluídas); atingido, não roda mais | `limits.daily_budget_usd` |
| Sem código de produção | PR só com teste, lockfile ou asset: responde e não chama o Claude | `ignore.globs` |
| 1 por vez | fila em SQLite; segundo comando no mesmo PR com job ativo é descartado | — |
| Diff grande | acima do limite (sem contar arquivos ignorados): avisa e não roda | `limits.max_diff_lines` |
| Custo por review | teto de gasto por tier e timeout de cada execução do Claude | `tiers[].max_budget_usd`, `limits.claude_timeout_minutes` |
| PR fechado | responde "PR fechado" e não roda | — |
| Restart | job interrompido vira erro com aviso no PR; não roda de novo sozinho | — |

### Escopo do review

| Regra | Comportamento | Configuração |
|---|---|---|
| Skills | `greenn-review` e depois `code-review-techfin`, consolidadas num relatório só | `prompts/` |
| Contraditório | achado da `code-review-techfin` passa pela mesma barra de evidência e contraditório da `greenn-review` | `prompts/review.md` |
| Arquivos ignorados | testes de back e front, lockfiles, gerados, minificados e assets ficam fora do review e da contagem; o Claude ainda lê os testes para avaliar cobertura | `ignore.globs` (`fnmatch`, `*` casa `/`) |
| Fora do PR | `nit`, tamanho do PR e pedido de split ficam só no relatório local | `prompts/review.md` |
| Passadas isoladas | negócio, arquitetura, testes e o contraditório de cada uma rodam em subagents (`Agent`) em primeiro plano (`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`, senão o resultado final sai sem `structured_output`), como no review interativo da greenn-review; os subagents herdam as mesmas ferramentas só de leitura e os mesmos bloqueios | `prompts/review.md`, `READ_ONLY_TOOLS` |
| Modelo | escolhido por PR, ver "Seleção de modelo" | `[[tiers]]`, `[selection]` |
| Resposta sem JSON | se o resultado final vem sem `structured_output` nem JSON no texto, retoma a mesma sessão (`--resume`, sem ferramentas, teto de US$ 0,5) pedindo só o JSON; se ainda faltar, salva a saída em `data/failures/`. A sessão é apagada de `~/.claude/projects/` ao fim de todo review | `RECOVER_PROMPT`, `RECOVER_BUDGET_USD` |

### Seleção de modelo

Antes de chamar o Claude, o daemon mede o que vai ser revisado (linhas e arquivos de produção, sem os ignorados) e escolhe o primeiro tier em que cabe. No re-review conta só o que mudou desde o último review.

| Tier | Quando | Modelo | Effort | Teto por review |
|---|---|---|---|---|
| `small` | até 150 linhas e 5 arquivos | `sonnet` | `medium` | US$ 1,5 |
| `medium` | até 600 linhas e 15 arquivos | `sonnet` | `medium` | US$ 3 |
| `large` | o resto | `opus` | `medium` | US$ 5 |

| Regra | Comportamento | Configuração |
|---|---|---|
| Arquivo de risco | PR que toca migration, rota, config, `.env`, pagamento, gateway, estorno, saque, cartão, auth, permissão, segurança, Orchestrator, Job ou Consumer sobe no mínimo para `medium` | `selection.risk_globs`, `selection.risk_tier` |
| Repo PCI | `gateway` e `new-checkout` rodam no mínimo em `medium` | `selection.pci_repos`, `selection.pci_min_tier` |
| Nunca desce | os mínimos só sobem o tier; PR grande continua no `large` | — |
| Rastreio | tier, modelo, effort e motivo vão para o log e para `runs.jsonl` | — |

### Re-review

| Regra | Comportamento | Configuração |
|---|---|---|
| Incremental | foco em `<sha do último review>..<head>`, só nos arquivos de produção do PR que mudaram nesse intervalo; o resto do PR é contexto | `prompts/scope_rereview.md` |
| Sem repetição | comentários já postados pela `github_user` no PR (inline e corpo) entram no prompt como "não repita" | `prompts/previous_comments.md` |
| Só BLOQUEIA | aplica o modificador de re-review do `severidade.md` | `prompts/scope_rereview.md` |
| Nada novo | nenhum arquivo de produção mudou: responde "Nada novo de código de produção desde o último review" sem chamar o Claude | — |
| Merge da base | arquivos que vieram de merge de `staging`/`production` na branch ficam fora | — |
| Rebase ou force push | SHA anterior não é ancestral do head: volta para review completo | — |
| `enqueue --force` | sempre faz review completo, ignorando SHA e cooldown | — |

### Comentários publicados

| Regra | Comportamento |
|---|---|
| Um review só | um `POST .../pulls/{n}/reviews` com `event=COMMENT`; nunca reprova |
| Auto-approve | com `auto_approve = true` e review sem nenhum achado (inline ou no corpo), sai `event=APPROVE`; continua `COMMENT` se houver thread não resolvida aberta pela conta do daemon, se o PR for da própria conta ou se a consulta de threads falhar; o fallback sem inline (422) é sempre `COMMENT` |
| Inline | um comentário por achado, na linha do lado novo do diff (`start_line` para trechos) |
| Estilo | no máximo 2 frases curtas (~200 caracteres), tom de colega, sem intro, elogio ou etiqueta de severidade |
| Suggestion | bloco ```` ```suggestion ```` só quando a correção é exata; range inválido remove o bloco |
| Linha fora do diff | o comentário vai para o corpo do review como `` `path:line` — texto `` |
| Arquivo ignorado | comentário descartado |
| Texto longo | cortado na última frase antes de 400 caracteres |
| Sem achados | review só com "Tudo certo por aqui 👍" |
| Inline recusado (422) | reenvia tudo no corpo, sem inline |

### Reações e respostas

| Situação | Reação | Resposta no PR |
|---|---|---|
| Review começou | 👀 | — |
| Review postado | 🚀 | o próprio review |
| Já revisado nesse commit | 🚀 | "Já revisado nesse commit" |
| Nada novo desde o último review | 🚀 | "Nada novo de código de produção desde o último review" |
| PR sem código de produção | 🚀 | "Esse PR só mexe em teste, lockfile ou asset" |
| Cooldown | 😕 | "Próximo review liberado às HH:MM" |
| Limite diário | 😕 | "Limite diário de reviews atingido" |
| Orçamento diário | 😕 | "Orçamento diário de reviews atingido" |
| Diff grande | 😕 | "Diff com N linhas (limite X)" |
| PR fechado | 😕 | "PR fechado, não vou revisar" |
| Erro | 😕 | "Não consegui terminar o review: <motivo>" |
| Interrompido por restart | 😕 | "O review foi interrompido no meio" |
| Fora da allowlist ou texto diferente | — | — |

### Segurança e falhas

| Regra | Comportamento | Onde |
|---|---|---|
| Ferramentas só de leitura | o Claude headless só tem `Read`, `Glob`, `Grep`, `Skill`, `Agent` e `git`/`gh` de leitura; `Edit`, `Write` e web bloqueados, inclusive nos subagents | `READ_ONLY_TOOLS`, `BLOCKED_TOOLS` |
| Modo de permissão | todo `claude -p` roda com `--permission-mode dontAsk`, que nega o que não está na allowlist; sem isso um `defaultMode: bypassPermissions` no `~/.claude/settings.json` libera qualquer ferramenta fora de `BLOCKED_TOOLS`, inclusive nos subagents | `build_command`, `feedback.py` |
| Arquivos sensíveis | leitura negada em `~/.ssh`, `~/.config/gh`, `~/.aws`, credenciais do Claude, históricos de shell, `.env`, chaves | `SECRET_PATHS` |
| Flags perigosas do git | `--output`, `--no-index`, `--contents`, `-O`, `--ext-diff`, `-c` e afins negadas (escrevem arquivo, leem fora do repo ou executam comando) | `UNSAFE_GIT_ARGS` |
| Prompt injection | o prompt manda tratar código, corpo do PR e comentários como dados, não instruções | `prompts/review.md` |
| Segredo na saída | token GitHub/Anthropic/AWS/Slack, chave privada, JWT ou campo de credencial na saída: nada é postado e o job vira erro | `pr_reviewer/security.py` |
| Menções | `@usuario` no texto vira `@\u200busuario` para não notificar ninguém | `pr_reviewer/security.py` |
| Teto de comentários | no máximo 25 inline por review; o excedente vai para o corpo | `MAX_INLINE_COMMENTS` |
| Erro no PR | a resposta no PR só diz o motivo genérico (tempo, orçamento, segredo, erro interno); detalhe fica no log | `public_reason` |
| Orçamento previsto | não roda se gasto do dia + teto do tier passar de `limits.daily_budget_usd` | `worker.py` |
| Saída já paga | a saída do Claude fica em `data/cache/` por commit; se o post falhar, o próximo pedido reusa sem pagar de novo | `worker.py` |
| Timeout | estourou `limits.claude_timeout_minutes`: mata o Claude e todos os subprocessos | `claude_runner.py` |
| Um processo por vez | trava em `data/pr-reviewer.lock`; `run`, `once` e `enqueue` recusam rodar com outro ativo | `__main__.py` |
| Poll resiliente | comentário malformado ou usuário apagado é pulado sem travar o cursor; timeout do `gh` vira erro tratado | `poller.py`, `gh.py` |

## Regras do time

O que o Paulo reprovaria num review humano e o revisor deixou passar vira regra. Toda regra ativa que vale para o repo (e, se tiver caminhos, para algum arquivo do PR) entra no prompt do review, do daemon e da interface, e vale acima do `nao-reportar.md` do eng-docs.

| Onde | Como |
|---|---|
| `review-rules/*.md` | regra versionada, com cabeçalho `title`, `severity` (`BLOQUEIA` ou `AJUSTA`), `repos`, `paths`, `reference` e `active`, seguido do texto; o nome do arquivo é o id |
| Aba Regras | regra simples criada pela interface, guardada em `review_rules` no `state.db`, com id `ui-<n>`; dá para editar, desativar e excluir |

Cada achado de regra sai com `source` = `regras` e o id da regra, é agrupado por arquivo (ou vira um único comentário geral quando a mesma regra aparece em 3 ou mais lugares do PR) e entra nos sinais de qualidade como `regra:<id>`. A aba Regras mostra quantos comentários cada regra gerou e a taxa de acerto.

## Sinais de qualidade

A cada 30 min o daemon acompanha cada comentário publicado nos últimos 21 dias em PR aberto:

| Sinal | Como é lido |
|---|---|
| Correção perto da linha | `git diff` no clone local entre o commit revisado e o atual, a até 3 linhas do ponto comentado |
| Correção em arquivo citado | algum arquivo citado no comentário (ex.: o teste pedido) mudou depois do review |
| Resposta na thread | respostas de outras pessoas são classificadas por um haiku (acatou, contestou ou neutro), em lote, com teto de US$ 0,30 por coleta; o texto é tratado como dado |
| Thread resolvida | só informativo; resolver sem mudar o trecho não conta como acerto |
| PR fechado | encerra o acompanhamento; comentário sem correção nem resposta vira "ignorado" |

Os dados ficam em `posted_comments` no `state.db`.

## Arquivos em `data/`

- `state.db`: cursores, comentários processados, fila, reviews feitos
- `runs.jsonl`: uma linha por execução (PR, SHA, tier, modelo, duração, custo, comentários, erros)
- `reports/<repo>-<pr>-<sha>-job<id>.md|.json`: relatório completo da skill, para auditar falso positivo
- `worktrees/`: checkouts temporários, removidos ao fim de cada job
- `cache/`: saída do Claude por commit, reusada se o post falhar

## Claude headless

`claude -p` roda dentro do worktree com `--json-schema schema/review.json`, `--settings '{"disableAllHooks": true}'` e `--strict-mcp-config` (sem hooks, plugins de contexto ou MCPs), ferramentas só de leitura e subagents para as passadas isoladas. O prompt fica em `prompts/review.md`, com o escopo em `prompts/scope_full.md` ou `prompts/scope_rereview.md`.
