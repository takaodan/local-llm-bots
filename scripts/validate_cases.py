"""評価用JSONLを検証。表記が一意な語だけを機械照合し、言い換えは judge で評価。"""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from local_llm_bots.model.prompts import has_images
from local_llm_bots.model.routing import resolve_job_mode
from local_llm_bots.worker.api import validate_job

CATEGORIES = (
    "followup_context", "answer_correction", "code_behavior",
    "conditions_exceptions", "no_hallucination", "long_explanation",
    "general_topic", "quoted_commands", "truncated_context",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def failures(answer, criteria):
    errors = [f"不足 {s}" for s in criteria["must_include"] if s not in answer]
    errors.extend(f"禁止 {s}" for s in criteria["must_not_include"] if s in answer)
    limit = criteria["max_lines"]
    if limit is not None and len(answer.splitlines()) > limit:
        errors.append("行数超過")
    return errors


def validate_input(job, category, criteria):
    require(isinstance(job, dict) and job.get("schemaVersion") == 2, "schemaVersion")
    target = job.get("targetPost")
    require(isinstance(target, dict) and nonempty(target.get("body")), "targetPost")
    dummy = {
        "jobId": "test", "roomId": 1, "postId": target.get("id"),
        "leaseToken": "test", "leaseExpiresAt": "2099-01-01T00:00:00Z",
    }
    validate_job(dummy | job)
    require(not has_images(job), "画像は対象外")
    meta = job["truncation"]
    require(meta.keys() <= {"targetPost", "parentPost", "history"}, "truncation")
    omitted = False
    for key, value in meta.items():
        require(isinstance(value, dict), f"truncation.{key}")
        if key == "history":
            count = value.get("omittedMessages")
            require(set(value) == {"omittedMessages"} and type(count) is int and count >= 0,
                    "history.omittedMessages")
            omitted |= count > 0
        else:
            require(set(value) == {"omitted"} and type(value["omitted"]) is bool,
                    f"{key}.omitted")
            omitted |= value["omitted"]
    history = job["history"]
    body = target["body"]
    text = body + "\n" + (job.get("question") or "")
    if category in ("followup_context", "answer_correction"):
        require(job["kind"] == "followup" and history, "追加質問と履歴が必要")
        if category == "answer_correction":
            require(any(m["role"] == "assistant" for m in history), "過去回答が必要")
            require(criteria["judge"], "訂正内容の判定基準が必要")
    elif category == "long_explanation":
        require(job["kind"] == "explanation" and len(body) >= 1000, category)
    elif category == "general_topic":
        require(resolve_job_mode(job) == category, category)
    elif category == "truncated_context":
        require(omitted, category)
    elif category == "code_behavior":
        require(re.search(r"`[^`]+`|\$ \S+|[A-Za-z_]\w*\(|[a-z]+ -\w", text), "コードはバッククォートで囲む")
    elif category == "quoted_commands":
        require(re.search(r'「[^」]+」|『[^』]+』|".+?"|`[^`]+`|^>.+', body, re.M), "引用が必要")
    elif category == "conditions_exceptions":
        require(re.search("場合|なら|ただし|但し|除|限|例外|訂正|変更|のみ|以外|とき|条件|原則", text), category)
    elif category == "no_hallucination":
        require(criteria["judge"] and re.search("不明|不足|推測|断定|未記載|明記|根拠|判断|特定|捏造|確認",
                                               " ".join(criteria["judge"])), "推測防止の判定基準が必要")


def validate_case(row):
    require(isinstance(row, dict), "行はオブジェクト")
    for key in ("id", "family_id", "generator"):
        require(nonempty(row.get(key)), key)
    require(row.get("split") in ("holdout", "dev", "train"), "split")
    require(row.get("category") in CATEGORIES, "category")
    require(type(row.get("reviewed")) is bool, "reviewed")
    criteria = row.get("criteria")
    require(isinstance(criteria, dict), "criteria")
    for key in ("must_include", "must_not_include", "judge"):
        values = criteria.get(key)
        require(isinstance(values, list) and all(map(nonempty, values)), key)
    limit = criteria.get("max_lines", False)
    require(limit is None or type(limit) is int and limit > 0, "max_lines")
    validate_input(row.get("input"), row["category"], criteria)
    for key in ("reference_answer", "bad_example"):
        require(key in row and (row[key] is None or nonempty(row[key])), key)
    reference = row["reference_answer"]
    if reference:
        errors = failures(reference, criteria)
        require(not errors, f"reference_answer {errors}")


def read_cases(paths, require_history12=False):
    seen = set()
    has_full_history = False
    for path in paths:
        with path.open(encoding="utf-8") as source:
            for number, line in enumerate(source, 1):
                try:
                    row = json.loads(line)
                    validate_case(row)
                    require(row["id"] not in seen, "id 重複")
                    seen.add(row["id"])
                    has_full_history |= len(row["input"]["history"]) == 12
                except ValueError as error:
                    raise ValueError(f"{path}:{number} {error}") from error
                yield row
    require(seen, "空のデータセット")
    require(has_full_history or not require_history12, "履歴12件のケースが必要")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--require-history12", action="store_true")
    args = parser.parse_args()
    print(Counter(row["category"] for row in read_cases(args.files, args.require_history12)))
