"""実行例: python3 scripts/benchmark_explain.py --repo . > after.jsonl"""

import argparse
import json
from pathlib import Path
import sys
import time

CASES = {
    "explain": [
        "簡単な質問はsolから軽量モデルのlunaに切り替える",
        "履歴を要約して次のチャットに引き継ぐ",
        "変更したファイルだけ同期する",
        "同じ計算結果をキャッシュする",
        "この結果は確か。",
    ],
    "evaluate": [
        "AIエージェントの実行回数を増やす（上限を節約する）方法は？",
        "ヤフージャパンの技術力について評価して",
        "キャッシュと履歴圧縮の違い",
        "長い会話の引き継ぎはどうやって",
        "入力トークンを減らすと質問回数も減りますか",
    ],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--model", default="qwen3:8b-q4_K_M")
    parser.add_argument("--limit", type=int, choices=range(1, 11), default=10)
    args = parser.parse_args()
    sys.path.insert(0, str(args.repo.resolve()))
    from local_llm_bots.model.prompts import resolve_mode
    from local_llm_bots.worker.runner import generate_explanation

    cases = [(mode, post) for mode, posts in CASES.items() for post in posts]
    for expected, post in cases[:args.limit]:
        start = time.monotonic()
        row = dict(post=post, expected=expected, mode=resolve_mode(post), model=args.model)
        try:
            result = generate_explanation(
                {"parentPost": None, "targetPost": {"body": post}},
                model=args.model, ollama_url="http://127.0.0.1:11434", timeout=90,
            )
            row["answer"] = result["body"]
        except (OSError, ValueError) as error:
            row["error"] = str(error)
        row["seconds"] = round(time.monotonic() - start, 2)
        print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
