"""Keep missing engagement counts distinct from measured zeroes."""

METRICS = ("comments", "reactions", "shares")


def metric_value(value):
    if isinstance(value, dict):
        count = metric_value(value.get("count"))
        if count is not None:
            return count
        return value.get("i18n_count") or None
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def metric_text(value):
    return "Chưa rõ" if value is None else str(value)
