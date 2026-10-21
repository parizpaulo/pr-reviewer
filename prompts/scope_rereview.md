Este é um re-review do PR #{pr_number}: ele já foi revisado no commit {previous_sha}. O checkout atual está no head ({head_sha}). Revise só o que mudou desde o último review, com duas skills, nesta ordem, e consolide os achados:

1. `/greenn-review {previous_sha}..{head_sha}`. Para contexto, leia o título e o corpo com `gh pr view {pr_number}`.
2. `/code-review-techfin` com "Revise o diff {previous_sha}..{head_sha} do PR #{pr_number}". Aplique só os itens do checklist que fazem sentido para a stack do repo (Helpers, tipagem PHP, migrations e Orchestrators não se aplicam a front).

Arquivos de produção alterados desde o último review:
{changed_files}

Se o range trouxer arquivos fora desta lista (ex.: merge da base na branch), ignore-os. Use o resto do PR só como contexto: não comente linha que não mudou desde {previous_sha}. Aplique o modificador de re-review do `severidade.md`: só BLOQUEIA, sem AJUSTA novo.
