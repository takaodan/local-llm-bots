"""16K固定で長い初回解説からの履歴追加と押し出しを計測。"""
import argparse
import os
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_common import write_jsonl
from local_llm_bots.model.ollama import configured_model, configured_url
from local_llm_bots.worker.api import validate_job
from local_llm_bots.worker.runner import generate_explanation
from scripts.benchmark_worker_history import cases, make_job


def metadata(text):
    size = len(text.encode("utf-8"))
    return dict(originalBytes=size, retainedBytes=size, retentionRatio=1, omitted=False, cut=None)


def turns():
    case = next(case for case in cases() if case[0] == "tail")
    body = case[1] + "\n期限は金曜。保存期間は14日。監視対象は転送量。"
    explanation = "同期試験の計画です。" + "".join(
        f"試験{i}では投稿の表示時間と失敗件数を記録し、遅延時の表示内容を確認しました。"
        for i in range(32)
    )
    history = [dict(role="assistant", content=explanation)]
    questions = [
        ("期限は何曜日？曜日だけ答えて。", "金曜"),
        ("保存期間を日数だけで答えて。", "14"),
        ("最終決定の色だけ答えて。", "藍色"),
        ("監視対象を一語で答えて。", "転送量"),
    ]
    for turn, (question, expected) in enumerate(questions, 1):
        # 変更前後で同じ入力になるように、次ターンには固定の正答を追加
        omitted = 2 if turn == 4 else 0
        selected = history[omitted:]
        job = make_job(case, 12)
        job["targetPost"].update(body=body, images=[])
        job["question"] = question
        job["history"] = selected
        job["truncation"]["targetPost"] = metadata(body)
        job["truncation"]["history"] = {
            "omittedMessages": omitted,
            "messages": [
                dict(index=i, sourceIndex=i + omitted, **metadata(item["content"]))
                for i, item in enumerate(selected)
            ],
        }
        yield validate_job(job), expected
        history.extend([
            dict(role="user", content=question),
            dict(role="assistant", content=expected),
        ])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True, help="試行ごとに異なる識別子を指定")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    os.environ.pop("WORKER_EVALUATION_LOG", None)
    for turn, (job, expected) in enumerate(turns(), 1):
        result = generate_explanation(
            job, model=configured_model(), ollama_url=configured_url(), timeout=90,
            num_ctx=16384, seed=args.seed, think=False, stats=True,
            system_prefix=f"[{args.run_id}]\n",
        )
        row = dict(run=args.run_id, turn=turn, seed=args.seed, history=len(job["history"]),
                   matched=expected in result["body"], **result["stats"])
        write_jsonl(sys.stdout, row)


if __name__ == "__main__":
    main()
