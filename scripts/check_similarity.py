"""入力の文字3-gramのJaccard係数が高いペアを表示。候補ありなら終了値1。"""

import argparse
import json
from pathlib import Path
import re
import unicodedata

if __package__:
    from .validate_cases import read_cases
else:
    from validate_cases import read_cases


def grams(job):
    parts = [(job.get("parentPost") or {}).get("body") or "", job["targetPost"]["body"]]
    parts.extend(message["content"] for message in job["history"])
    parts.append(job.get("question") or "")
    text = unicodedata.normalize("NFKC", "".join(parts)).casefold()
    text = re.sub(r"\d+", "#", re.sub(r"\s+", "", text))
    return {text[i:i+3] for i in range(max(1, len(text)-2))}


def candidates(rows, threshold, cross_split=False, last=None):
    previous = []
    for index, row in enumerate(rows):
        current = grams(row["input"])
        if last is None or index >= len(rows) - last:
            for other, tokens in previous:
                if cross_split and row["split"] == other["split"]:
                    continue
                if min(len(tokens), len(current)) < threshold * max(len(tokens), len(current)):
                    continue
                common = len(tokens & current)
                score = common / (len(tokens) + len(current) - common)
                if score >= threshold:
                    yield other["id"], row["id"], score
        previous.append((row, current))


def filter_holdout(rows, threshold, destination):
    """holdoutを保護し、類似するdev・trainを除いた新しいファイルを作成。"""
    by_id = {row["id"]: row for row in rows}
    splits = {row["split"] for row in rows}
    if splits != {"holdout", "dev", "train"}:
        raise ValueError("全3 split が必要です")
    removed = set()
    for left, right, score in candidates(rows, threshold, cross_split=True):
        a, b = by_id[left], by_id[right]
        if b["split"] == "holdout":
            a, b = b, a
        if a["split"] == "holdout":
            removed.add(b["id"])
            print(a["id"], b["id"], round(score, 3))
    destination.mkdir(exist_ok=False)
    for split, name in (("dev", "dev.jsonl"), ("train", "train_candidates.jsonl")):
        with (destination / name).open("x", encoding="utf-8") as output:
            for row in rows:
                if row["split"] == split and row["id"] not in removed:
                    print(json.dumps(row, ensure_ascii=False), file=output)
    print(f"除外 {len(removed)}件")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--threshold", type=float, default=0.65)
    parser.add_argument("--cross-split", action="store_true")
    parser.add_argument("--last", type=int, help="末尾N件を既存行および相互に照合")
    parser.add_argument("--filter-holdout", type=Path, help="全生成後に除外済みdev・trainを新規ディレクトリに保存")
    args = parser.parse_args()
    if args.filter_holdout and (args.last or args.cross_split):
        parser.error("--filter-holdout は全件照合専用")
    if not 0 < args.threshold <= 1 or args.last is not None and args.last < 1:
        parser.error("threshold は (0,1]、last は正数")
    rows = list(read_cases(args.files))
    if args.filter_holdout:
        filter_holdout(rows, args.threshold, args.filter_holdout)
        raise SystemExit(0)
    found = False
    for left, right, score in candidates(rows, args.threshold,
                                         args.cross_split, args.last):
        print(left, right, round(score, 3))
        found = True
    raise SystemExit(int(found))
