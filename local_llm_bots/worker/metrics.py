"""Ollamaの試行別計測と再試行を含む合計値。"""

METRIC_KEYS = (
    "total_duration",
    "load_duration",
    "prompt_eval_duration",
    "eval_duration",
    "prompt_eval_count",
    "prompt_eval_cached_count",
    "eval_count",
)


def attempt_metrics(result):
    metrics = {key: result.get(key) for key in ("done_reason", *METRIC_KEYS)}
    # 入力計測済みで再利用数のキーが省略された試行のみゼロ補完
    if metrics["prompt_eval_count"] is not None and "prompt_eval_cached_count" not in result:
        metrics["prompt_eval_cached_count"] = 0
    return metrics


def aggregate_metrics(attempts):
    totals = {"done_reason": attempts[-1]["done_reason"]}
    for key in METRIC_KEYS:
        values = [attempt[key] for attempt in attempts]
        totals[key] = sum(values) if None not in values else None
    return totals
