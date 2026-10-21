ALL_GOOD = "Tudo certo por aqui 👍"


def review_header(head_sha: str) -> str:
    return f"Review automático do commit `{head_sha[:7]}`."


def already_reviewed(head_sha: str) -> str:
    return f"Já revisado nesse commit (`{head_sha[:7]}`). Sobe um commit novo pra pedir outro."


def nothing_new(previous_sha: str) -> str:
    return f"Nada novo de código de produção desde o último review (`{previous_sha[:7]}`)."


def no_production_code() -> str:
    return "Esse PR só mexe em teste, lockfile ou asset, nada de código de produção pra revisar."


def cooldown(available_at: str) -> str:
    return f"Esse PR foi revisado há pouco. Próximo review liberado às {available_at}."


def daily_limit() -> str:
    return "Limite diário de reviews atingido. Tenta de novo amanhã."


def daily_budget() -> str:
    return "Orçamento diário de reviews atingido. Tenta de novo amanhã."


def diff_too_large(lines: int, limit: int) -> str:
    return f"Diff com {lines} linhas (limite {limit}). Grande demais pro review automático, pede um review manual."


def pull_closed() -> str:
    return "PR fechado, não vou revisar."


def repo_not_configured(repo: str) -> str:
    return f"Não tenho clone local de `{repo}` configurado, não consegui revisar."


def interrupted() -> str:
    return "O review foi interrompido no meio. Comenta o comando de novo pra tentar outra vez."


def failed(reason: str) -> str:
    return f"Não consegui terminar o review: {reason}"
