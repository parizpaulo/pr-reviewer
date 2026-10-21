TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
MODEL_USAGE_KEYS = {
    "input_tokens": "inputTokens",
    "output_tokens": "outputTokens",
    "cache_read_tokens": "cacheReadInputTokens",
    "cache_write_tokens": "cacheCreationInputTokens",
}
USAGE_KEYS = {
    "input_tokens": "input_tokens",
    "output_tokens": "output_tokens",
    "cache_read_tokens": "cache_read_input_tokens",
    "cache_write_tokens": "cache_creation_input_tokens",
}


def extract_tokens(raw: dict) -> dict[str, int] | None:
    models = raw.get("modelUsage") or {}
    if models:
        return {field: sum(int(model.get(key) or 0) for model in models.values())
                for field, key in MODEL_USAGE_KEYS.items()}
    usage = raw.get("usage")
    if usage:
        return {field: int(usage.get(key) or 0) for field, key in USAGE_KEYS.items()}
    return None


def total_tokens(tokens: dict | None) -> int | None:
    if not tokens:
        return None
    values = [tokens.get(field) for field in TOKEN_FIELDS]
    if all(value is None for value in values):
        return None
    return sum(value or 0 for value in values)
