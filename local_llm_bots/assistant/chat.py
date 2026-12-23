from contextlib import closing
import time

from ..model.ollama import generate_stream
from .prompts import build_messages


def events(settings, messages):
    start = time.monotonic()
    ttft = None
    stream = generate_stream(
        build_messages(settings.system, messages),
        num_predict=settings.predict,
        temperature=settings.temperature,
        timeout=settings.timeout,
        think=settings.think,
    )
    with closing(stream):
        for chunk in stream:
            content = chunk["message"]["content"]
            if content:
                if ttft is None:
                    ttft = round((time.monotonic() - start) * 1000)
                yield "delta", {"content": content}
            if chunk["done"]:
                metrics = {"reason": chunk.get("done_reason", "stop"), "ttft_ms": ttft}
                for key in ("eval_count", "prompt_eval_cached_count"):
                    if type(chunk.get(key)) is int:
                        metrics[key] = chunk[key]
                if type(chunk.get("load_duration")) is int:
                    metrics["load_duration_ms"] = round(chunk["load_duration"] / 1_000_000, 3)
                yield "done", metrics
