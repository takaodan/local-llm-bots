"""回答を生成し、モデル別・開始日時別のJSONLへ保存。"""

import argparse
import json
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


def resume_offset(path, cases, settings):
    """保存済みの入力と生成設定が先頭から一致することを確認。"""
    count = 0
    with path.open(encoding="utf-8") as source:
        for count, line in enumerate(source, 1):
            if not line.endswith("\n") or count > len(cases):
                raise ValueError(f"再開できない出力行 {count}")
            result = json.loads(line)
            expected = cases[count - 1] | settings
            if not isinstance(result, dict) or not isinstance(result.get("answer"), str):
                raise ValueError(f"回答が不正な出力行 {count}")
            if any(key not in result or result[key] != value for key, value in expected.items()):
                raise ValueError(f"入力または生成設定が異なる出力行 {count}")
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, help="保存先を指定。既存ファイルは上書きしない")
    parser.add_argument("--model")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cases", type=Path, help="評価用JSONL。既定で全件を生成")
    parser.add_argument("--resume", action="store_true", help="--cases と既存の --output を指定して続きから生成")
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--thinking", choices=("default", "on", "off"), default="default",
        help="Thinkingの設定。defaultはワーカーの既定設定を使う",
    )
    args = parser.parse_args(argv)
    if args.resume and not (args.cases and args.output and args.output.is_file()):
        parser.error("--resume には --cases と既存の --output が必要です")
    if args.limit is not None and (args.limit < 1 or not args.cases and args.limit > 10):
        parser.error("limit は正数。固定題材では最大10件")
    sys.path.insert(0, str(args.repo.resolve()))
    from local_llm_bots.model.ollama import configured_model, configured_url
    from local_llm_bots.model.prompts import resolve_job_mode, resolve_mode
    from local_llm_bots.worker.runner import generate_explanation

    if args.cases:
        if __package__:
            from .validate_cases import read_cases
        else:
            from validate_cases import read_cases
        cases = list(read_cases([args.cases]))
    else:
        cases = [dict(expected=mode, post=post, mode=resolve_mode(post))
                 for mode, posts in CASES.items() for post in posts]
    args.model = args.model or configured_model()
    started_at = datetime.now().astimezone()
    # モデル名をパスとして解釈させず、名前空間付きモデルも単一ディレクトリへ保存
    model_dir = re.sub(r"[^A-Za-z0-9_.-]+", "-", args.model).strip(".-") or "model"
    stamp = started_at.strftime("%Y%m%dT%H%M%S%f%z")
    output_path = args.output or (
        (args.cases.parent if args.cases else args.repo / "benchmarks") / model_dir
        / f"{stamp}_thinking-{args.thinking}.answers.jsonl"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cases = cases[:args.limit]
    settings = dict(model=args.model, thinking=args.thinking, seed=args.seed)
    offset = resume_offset(output_path, cases, settings) if args.resume else 0
    with output_path.open("a" if args.resume else "x", encoding="utf-8") as output:
        print(f"保存先: {output_path}", file=sys.stderr)
        for case in cases[offset:]:
            start = time.monotonic()
            row = dict(case, **settings, run_started_at=started_at.isoformat())
            if args.cases:
                job = case["input"]
                row["mode"] = resolve_job_mode(job)
            else:
                job = {"parentPost": None, "targetPost": {"body": case["post"]}}
            try:
                # モデル系列ごとの既定動作と明示的なオン・オフを同じ入力で比較
                think = {"default": None, "on": True, "off": False}[args.thinking]
                result = generate_explanation(
                    job,
                    model=args.model, ollama_url=configured_url(), timeout=90,
                    think=think, seed=args.seed, stats=True,
                )
                row["answer"] = result["body"]
                row["stats"] = result["stats"]
            except (OSError, ValueError) as error:
                row["error"] = str(error)
                if args.cases:
                    row["answer"] = ""
            row["seconds"] = round(time.monotonic() - start, 2)
            write_jsonl(output, row)


if __name__ == "__main__":
    main()
