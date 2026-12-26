"""回答を生成し、モデル別・開始日時別のJSONLへ保存。"""

import argparse
from datetime import datetime
import re
from pathlib import Path
import sys
import time

if __package__:
    from .benchmark_common import write_jsonl
else:
    from benchmark_common import write_jsonl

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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, help="保存先を指定。既存ファイルは上書きしない")
    parser.add_argument("--model")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--limit", type=int, choices=range(1, 11), default=10)
    parser.add_argument(
        "--thinking", choices=("default", "on", "off"), default="default",
        help="Thinkingの設定。defaultはワーカーの既定設定を使う",
    )
    args = parser.parse_args(argv)
    sys.path.insert(0, str(args.repo.resolve()))
    from local_llm_bots.model.ollama import configured_model, configured_url
    from local_llm_bots.model.prompts import resolve_mode
    from local_llm_bots.worker.runner import generate_explanation

    args.model = args.model or configured_model()
    started_at = datetime.now().astimezone()
    # モデル名をパスとして解釈させず、名前空間付きモデルも単一ディレクトリへ保存
    model_dir = re.sub(r"[^A-Za-z0-9_.-]+", "-", args.model).strip(".-") or "model"
    stamp = started_at.strftime("%Y%m%dT%H%M%S%f%z")
    output_path = args.output or (
        args.repo / "benchmarks" / model_dir
        / f"{stamp}_thinking-{args.thinking}.answers.jsonl"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    # 排他作成で同名の測定結果の消失を防止
    with output_path.open("x", encoding="utf-8") as output:
        print(f"保存先: {output_path}", file=sys.stderr)
        cases = [(mode, post) for mode, posts in CASES.items() for post in posts]
        for expected, post in cases[:args.limit]:
            start = time.monotonic()
            row = dict(post=post, expected=expected, mode=resolve_mode(post),
                       model=args.model, thinking=args.thinking, seed=args.seed,
                       run_started_at=started_at.isoformat())
            try:
                # モデル系列ごとの既定動作と明示的なオン・オフを同じ入力で比較
                think = {"default": None, "on": True, "off": False}[args.thinking]
                result = generate_explanation(
                    {"parentPost": None, "targetPost": {"body": post}},
                    model=args.model, ollama_url=configured_url(), timeout=90,
                    think=think, seed=args.seed, stats=True,
                )
                row["answer"] = result["body"]
                row["stats"] = result["stats"]
            except (OSError, ValueError) as error:
                row["error"] = str(error)
            row["seconds"] = round(time.monotonic() - start, 2)
            write_jsonl(output, row)


if __name__ == "__main__":
    main()
