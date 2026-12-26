"""devの校正ペアを検証し、採点入力の作成または人との一致率の集計を行う。"""

import argparse
from collections import defaultdict
import json
from pathlib import Path

if __package__:
    from .validate_cases import nonempty, read_cases, require
else:
    from validate_cases import nonempty, read_cases, require


def calibration_rows(dev, pairs):
    cases = {row["id"]: row for row in read_cases([dev])}
    require(all(row["split"] == "dev" for row in cases.values()), "dev 専用")
    groups = defaultdict(list)
    for number, line in enumerate(pairs.read_text(encoding="utf-8").splitlines(), 1):
        row = json.loads(line)
        require(isinstance(row, dict), f"{number}行目")
        for key in ("case_id", "pair_id", "answer", "reason"):
            require(nonempty(row.get(key)), f"{number}行目 {key}")
        for key in ("expected_pass", "reviewed"):
            require(type(row.get(key)) is bool, f"{number}行目 {key}")
        require(row["case_id"] in cases, f"{number}行目 case_id")
        groups[row["pair_id"]].append(row)
    require(groups, "校正ペアなし")
    for pair_id, group in groups.items():
        require(len(group) == 2, pair_id)
        left, right = group
        require(left["case_id"] == right["case_id"] and left["answer"] != right["answer"], pair_id)
        # 人の再判定で両回答の合否が一致した場合も集計対象に含める
        if not any(item["reviewed"] for item in group):
            require(left["expected_pass"] != right["expected_pass"], pair_id)
        for index, item in enumerate(group):
            # 正解ラベルと理由を採点入力から分離
            yield dict(cases[item["case_id"]], id=f"{pair_id}/{index}", pair_id=pair_id,
                       case_id=item["case_id"], answer=item["answer"]), item


def report(rows, results, include_unreviewed=False):
    scores = {}
    for line in results.read_text(encoding="utf-8").splitlines():
        result = json.loads(line)
        if "evaluation_error" not in result:
            require(result["id"] not in scores, "採点重複")
            scores[result["id"]] = result
    total = correct = negatives = missed = 0
    for case, label in rows:
        if not include_unreviewed and not label["reviewed"]:
            continue
        result = scores.get(case["id"])
        require(result and all(result.get(k) == case[k] for k in
                               ("case_id", "answer", "input", "criteria")), f"採点要確認 {case['id']}")
        passed = result.get("gemini_evaluation", {}).get("passed")
        require(type(passed) is bool, "judge判定なし")
        total += 1
        correct += passed == label["expected_pass"]
        if not label["expected_pass"]:
            negatives += 1
            missed += passed
    for name, count, base in (("一致率", correct, total), ("誤答の見逃し率", missed, negatives)):
        rate = f"{count / base:.1%}" if base else "算出不可"
        print(f"{name} {count}/{base} ({rate})")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dev", type=Path)
    parser.add_argument("pairs", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--output", type=Path, help="evaluate_benchmark.py 用入力")
    action.add_argument("--results", type=Path, help="採点結果。人が確認した回答のみ集計")
    args = parser.parse_args(argv)
    rows = list(calibration_rows(args.dev, args.pairs))
    print(f"{len(rows)//2}組、未確認 {sum(not label['reviewed'] for _, label in rows)}回答")
    if args.output:
        with args.output.open("x", encoding="utf-8") as output:
            for case, _ in rows:
                print(json.dumps(case, ensure_ascii=False), file=output)
    if args.results:
        print("全回答の期待値との比較" if args.include_unreviewed else "人の確認済み回答との比較")
        report(rows, args.results, args.include_unreviewed)


if __name__ == "__main__":
    main()
