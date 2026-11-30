# Auto-approve de PR sem achados — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Review automático limpo sai com `event=APPROVE` quando `auto_approve` está ligado e nada pendente impede.

**Architecture:** `ReviewPlan` ganha `is_clean`. `gh.py` ganha consulta de threads abertas por autor. `Worker._post_review` decide o `event` antes de postar.

**Tech Stack:** Python 3.12 stdlib, `gh` CLI, `unittest`.

**Spec:** `docs/superpowers/specs/2026-11-30-auto-approve-design.md`

## Global Constraints

- Sem dependência nova; GitHub só via `gh`.
- Sem comentários no código; estilo dos módulos existentes.
- `auto_approve` padrão `false`.
- Approve só com zero inline e zero itens no corpo (`messages.ALL_GOOD`).
- Thread não resolvida com raiz de `github_user`, autor do PR = `github_user` ou `GhError` na consulta: `event=COMMENT`.
- Comparação de login case-insensitive.
- Testes: `python3 -m unittest discover -s tests -t .`

## Review Focus

- PR sem `user` no payload do `get_pull`: tratar autor como desconhecido, sem quebrar; segue para checagem de threads.
- Threads paginadas (>100): `has_open_threads_by` precisa seguir `pageInfo` como `find_review_thread`.
- Thread com raiz de outro autor (CodeRabbit, dev) aberta: não bloqueia approve.
- `--dry-run`: grava payload com `event` decidido; não consulta nada que poste.
- Login com caixa diferente (`ParizPaulo` vs `parizpaulo`) deve casar.

---

### Task 1: Config `auto_approve`, `ReviewPlan.is_clean` e `gh.has_open_threads_by`

**Files:**
- Modify: `pr_reviewer/config.py` (`Config`, `parse_config`)
- Modify: `pr_reviewer/review.py` (`ReviewPlan`)
- Modify: `pr_reviewer/gh.py` (após `find_review_thread`)
- Modify: `config.example.toml` (chave top-level após `resolve_commands`)
- Test: `tests/test_review.py`, novo `tests/test_gh.py`, novo `tests/test_config.py` usando `make_config(**overrides)` de `tests/helpers.py`

**Interfaces:**
- Produces: `Config.auto_approve: bool = False`; `ReviewPlan.is_clean -> bool` (property); `gh.has_open_threads_by(repo: str, number: int, login: str) -> bool`

- [ ] **Step 1: Testes falhando**
  - `test_no_findings_plan_is_clean`: `build()` sem achados → `plan.is_clean` True.
  - `test_general_finding_plan_is_not_clean`: `build(general=["x"])` → False. Com um comment inline válido → False.
  - `tests/test_gh.py`, mock de `gh.graphql` retornando duas páginas: página 1 com thread aberta de `dev1` e thread resolvida de `parizpaulo`; página 2 com thread aberta de `ParizPaulo` → `has_open_threads_by("org/repo", 10, "parizpaulo")` True; sem a página 2 → False; segunda chamada recebe `after` do `endCursor`.
  - `tests/test_config.py`: `make_config()` → `auto_approve` False; `make_config(auto_approve=True)` → True.
- [ ] **Step 2:** rodar testes, esperar FAIL.
- [ ] **Step 3: Implementar.** `is_clean`: `not payload["comments"] and payload["body"] == messages.ALL_GOOD`. `has_open_threads_by` reusa `REVIEW_THREADS_QUERY` com mesma paginação de `find_review_thread`; True se algum nó `isResolved` False e autor da raiz (lower) == `login.lower()`. `parse_config`: `auto_approve=bool(raw.get("auto_approve", False))`. `config.example.toml`: `auto_approve = false`.
- [ ] **Step 4:** rodar suíte completa, esperar OK.
- [ ] **Step 5: Commit** `feat(review): base para auto-approve (config, is_clean, threads abertas)`

### Task 2: Decisão do `event` no worker + README

**Files:**
- Modify: `pr_reviewer/worker.py` (`process` passa `pull` para `_post_review`; `_post_review`)
- Modify: `README.md:159` (regra "Um review só")
- Test: `tests/test_worker.py`

**Interfaces:**
- Consumes: `Config.auto_approve`, `ReviewPlan.is_clean`, `gh.has_open_threads_by`
- Produces: `Worker._review_event(job: Job, pull: dict, plan: ReviewPlan) -> str` retornando `"APPROVE"` ou `"COMMENT"`; `_post_review(job, pull, plan)`

- [ ] **Step 1: Testes falhando** (output limpo = `{"comments": [], "general": [], "report_markdown": "# r"}`; `PULL` com `"user": {"login": "dev1"}`; `self.config = replace(self.config, auto_approve=True)` quando ligado; `self.gh.has_open_threads_by.return_value = False`)
  - `test_clean_review_approves_when_enabled`: payload `event == "APPROVE"`, `body == messages.ALL_GOOD`.
  - `test_clean_review_comments_when_disabled`: `auto_approve` False → `COMMENT`; `has_open_threads_by` não chamado.
  - `test_review_with_findings_never_approves`: `OUTPUT` padrão + ligado → `COMMENT`.
  - `test_open_thread_blocks_approve`: `has_open_threads_by` True → `COMMENT`, chamado com `("org/repo", 10, "parizpaulo")`.
  - `test_own_pull_is_not_approved`: autor `ParizPaulo` → `COMMENT`.
  - `test_thread_lookup_failure_falls_back_to_comment`: `has_open_threads_by.side_effect = GhError(["api"], 1, "HTTP 502")` → `COMMENT`, review postado.
  - `test_pull_without_user_still_checks_threads`: `PULL` sem `user` → `APPROVE` quando sem thread.
  - `test_dry_run_writes_approve_event`: `Worker(self.config, self.state, dry_run=True)` → arquivo em `data_dir/dry-run/org-repo-10.json` com `"event": "APPROVE"`; `post_review` não chamado.
- [ ] **Step 2:** rodar `python3 -m unittest tests.test_worker`, esperar FAIL.
- [ ] **Step 3: Implementar.** `_review_event` retorna `COMMENT` na primeira falha: `auto_approve` desligado, `not plan.is_clean`, autor == `github_user` (lower), `GhError` em `has_open_threads_by`, thread aberta. Logar motivo com `log.info("%s#%s: sem approve (%s)", ...)`. `_post_review` seta `plan.payload["event"]` antes do dry-run/POST. Fallback 422 (`body_only_payload`) continua `COMMENT`.
- [ ] **Step 4:** README linha "Um review só": `event=COMMENT`; com `auto_approve = true` e review sem achado, `event=APPROVE`, exceto se houver thread aberta pela conta do daemon, se o PR for da própria conta ou se a consulta de threads falhar. Chave `auto_approve`. Rodar suíte completa, esperar OK.
- [ ] **Step 5: Commit** `feat(worker): aprovar PR quando o review sai sem achados`
