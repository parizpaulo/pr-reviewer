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

## Rodar em background

```bash
mkdir -p ~/.config/systemd/user
ln -sf ~/pr-reviewer/systemd/pr-reviewer.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now pr-reviewer
journalctl --user -u pr-reviewer -f
loginctl enable-linger "$USER"            # opcional: roda sem sessão aberta
```

## Regras de limitação

| Regra | Comportamento |
|---|---|
| Allowlist | comando de quem não está na lista é ignorado em silêncio |
| Texto exato | só o comando sozinho (espaços e maiúsculas ignorados); menção no meio de texto não dispara |
| Só conversa do PR | comentário em linha de review não dispara |
| 1 review por SHA | mesmo head SHA: responde "Já revisado nesse commit" |
| Cooldown por PR | `limits.cooldown_minutes` depois do último review, mesmo com commit novo |
| Limite diário | `limits.daily_reviews` execuções do Claude por dia (falhas contam) |
| 1 por vez | fila em SQLite; segundo comando no mesmo PR enquanto há job ativo é descartado |
| Diff grande | acima de `limits.max_diff_lines` (sem contar arquivos ignorados): avisa e não roda |
| Arquivos ignorados | `ignore.globs` (`fnmatch`, `*` casa `/`): fora do review e da contagem |
| Custo | `limits.max_budget_usd` por review, `limits.claude_timeout_minutes` de timeout |
| Restart | job interrompido vira erro com aviso no PR; não roda de novo sozinho |

Edição de comentário não redispara: para pedir de novo, comente de novo.

## Arquivos em `data/`

- `state.db`: cursores, comentários processados, fila, reviews feitos
- `runs.jsonl`: uma linha por execução (PR, SHA, duração, custo, comentários, erros)
- `reports/<repo>-<pr>-<sha>-job<id>.md|.json`: relatório completo da skill, para auditar falso positivo
- `worktrees/`: checkouts temporários, removidos ao fim de cada job

## Claude headless

`claude -p` roda dentro do worktree com `--json-schema schema/review.json`, `--settings '{"disableAllHooks": true}'` e `--strict-mcp-config` (sem hooks, plugins de contexto ou MCPs), ferramentas só de leitura e sem subagents. O prompt fica em `prompts/review.md`.
