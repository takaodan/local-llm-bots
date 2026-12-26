"""同じ質問列を複数の生成設定で実行し、回答と計測値をJSON Linesで出力。"""

import argparse
from dataclasses import replace
from pathlib import Path
import sys
import time

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_common import write_jsonl
from local_llm_bots.assistant.chat import events
from local_llm_bots.assistant.persona import Settings, load_persona
from local_llm_bots.assistant.validation import validate
from local_llm_bots.model.ollama import configured_model, configured_num_ctx


def conversation(settings, questions):
    history = []
    for turn, question in enumerate(questions, 1):
        messages = history + [{"role": "user", "content": question}]
        validate({"messages": messages}, settings)
        start = time.monotonic()
        parts = []
        for event, data in events(settings, messages):
            if event == "delta":
                parts.append(data["content"])
            elif event == "done":
                break
            else:
                raise ValueError("生成失敗")
        else:
            raise ValueError("完了通知がありません")
        answer = "".join(parts)
        yield {
            "turn": turn,
            "question": question,
            "answer": answer,
            "total_ms": round((time.monotonic() - start) * 1000),
            **data,
        }
        history = messages + [{"role": "assistant", "content": answer}]
        history = history[-settings.history:] if settings.history else []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--persona", type=Path, default=Path("examples/personas/guide"))
    parser.add_argument("--questions", type=Path, default=Path("examples/assistant-questions.txt"))
    args = parser.parse_args()
    questions = [line.strip() for line in args.questions.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not questions:
        parser.error("質問を1行に1件以上指定してください")
    base = Settings(load_persona(args.persona))
    for predict, temperature in [(128, 0.6), (256, 0.6), (256, 0.35), (128, 0.35)]:
        settings = replace(base, predict=predict, temperature=temperature)
        config = {"model": configured_model(), "num_ctx": configured_num_ctx(),
                  "num_predict": predict, "temperature": temperature}
        try:
            for row in conversation(settings, questions):
                write_jsonl(sys.stdout, {**config, **row})
        except (OSError, ValueError) as exc:
            sys.exit(f"測定中断 {config} {exc}")


if __name__ == "__main__":
    main()
