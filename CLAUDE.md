# CLAUDE.md

Daemon local que revisa PRs da Greenn quando alguém da allowlist comenta `@parizpaulo review`. Detecta por polling com `gh`, roda `claude -p` com as skills `greenn-review` e `code-review-techfin` num worktree do PR e posta um review com comentários inline. Visão geral e tabelas de regras no `README.md`.

## Git

- Neste repositório você pode commitar e dar push sem pedir confirmação. Esta regra substitui a regra global de nunca commitar automaticamente.
- Faça um commit por mudança coerente, com Conventional Commits (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`).
- Rode os testes antes de cada commit. Não commite com teste falhando.
- Nunca commite `data/`, que guarda o estado, os relatórios e os worktrees.
- `config.toml` pode ser commitado porque não tem segredo. Se algum dia precisar de token ou chave, use variável de ambiente.
- Pull Request continua só a pedido.

## Stack

- Python 3.12 só com stdlib. Não adicione dependência, pip ou venv.
- Toda interação com GitHub passa pelo `gh` (`pr_reviewer/gh.py`). Não use SDK nem token separado.
- Mantenha o estilo dos módulos existentes: dataclasses, funções pequenas e sem comentários.

## Comandos

```bash
python3 -m unittest discover -s tests -t .      # testes
python3 -m pr_reviewer status                   # fila, reviews recentes, rate limit
python3 -m pr_reviewer once --dry-run           # um ciclo de poll sem efeito
python3 -m pr_reviewer enqueue <owner/repo> <pr> --dry-run [--force]
systemctl --user restart pr-reviewer            # aplica mudança de código ou config
journalctl --user -u pr-reviewer -f             # logs do daemon
```

## Regras de trabalho

- O daemon roda como serviço systemd de usuário e carrega código e config só no start. Depois de qualquer mudança em `pr_reviewer/`, `prompts/`, `schema/` ou `config.toml`, rode `systemctl --user restart pr-reviewer`. Antes, confira em `status` que nenhum job está `running`.
- Pare o serviço antes de rodar `enqueue` ou `once` manualmente (`systemctl --user stop pr-reviewer`) e suba de novo depois. A trava `data/pr-reviewer.lock` faz o comando manual recusar se o daemon estiver rodando.
- Cada execução real do Claude custa dinheiro e conta no limite e no orçamento diário. Teste com `--dry-run` e diga o custo esperado antes de rodar. Comando que posta no GitHub (comentário, reação, review) só com o ok do usuário.
- Mudança de comportamento exige teste novo ou ajustado em `tests/`. Mock do `gh` e do `run_review` como em `tests/test_worker.py`; nada de chamada real em teste.
- Toda regra nova ou alterada (gatilho, limite, tier, re-review, reação, resposta) atualiza a tabela correspondente na seção "Regras" do `README.md` e, se tiver chave nova, o `config.example.toml`.
- Os textos que vão para o PR ficam em `pr_reviewer/messages.py` e em `prompts/`: curtos, informais, em português, sem intro nem elogio.
- A interface (`pr_reviewer/ui/`, `web/`) nunca publica no PR sem o clique explícito em um finding aprovado. Não crie fluxo que publique em lote, automaticamente ou ao terminar o review. Ela fica fora dos limites do daemon e não grava em `jobs`/`reviews`.
- O front é JS puro sem build. Monte DOM com `h()`/`textContent`; `innerHTML` só para o markdown do relatório, que é escapado antes.
- Biblioteca de front entra vendorizada em `web/vendor/` com versão fixa e licença ao lado, registrada em `STATIC_FILES`. Nada de CDN: a CSP é só `'self'`.
- Toda animação passa por `web/fx.js`. Animações ficam sempre ligadas (sem opção de desligar), mas a interface precisa funcionar igual se a biblioteca não carregar.
- O Claude headless roda só com ferramentas de leitura (`READ_ONLY_TOOLS` em `pr_reviewer/claude_runner.py`). Não libere escrita, `git push`, `git fetch`, `git grep` nem `gh api` nessa lista, e não remova itens de `SECRET_PATHS`, `UNSAFE_GIT_ARGS` ou da checagem de `security.py`. Mudança nessas listas exige teste real barato (haiku, diretório temporário com `.env` falso) confirmando que o bloqueio continua.
- Bloqueio que o Paulo reportar (algo que ele reprovaria e o review deixou passar) vira regra em `review-rules/` ou na aba Regras, não texto solto no `prompts/review.md`. Regra técnica que já existe no eng-docs é citada em `reference`, não copiada.
- Para medir custo e qualidade, use `data/runs.jsonl` e os relatórios em `data/reports/`. Não chute: os tetos e os tiers do `config.toml` foram calibrados com esses dados.
