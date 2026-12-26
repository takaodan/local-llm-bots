# 評価ケースの生成と判定

## セッションA・Bの開始前

セッション0の未コミット変更を含む作業ツリーで実行する。別のクローンやクラウドには
変更や非公開フォルダが自動で共有されない。以下の DATA をリポジトリ外の保存先に置き換える。
各セッションは自分の確認コマンドだけを実行し、失敗したら生成せず報告する。

```bash
export PYTHONDONTWRITEBYTECODE=1
DATA='<PRIVATE_DATA_DIR>'
```

- A は `python3 scripts/check_eval_access.py A "$DATA"` で holdout だけを確認。
- B は `python3 scripts/check_eval_access.py B "$DATA"` で dev・train だけを確認。

## 合格条件と追記

- id は split 名を先頭に付け全体で一意にする。合成テキストだけを扱い、reviewed は false。
- must_include と must_not_include は指定された識別子、固定の数値表記など、表記が一意な語だけに使用。
  「14日」と「2週間」のように言い換えが成立する条件は judge に書く。機械条件がなければ空配列を使う。
  bad_example は文字列の形式だけ検証し、意味の誤りは judge と目視で確認する。
- truncation は省略がなければ {}。該当項目だけを次の形で指定する。
  `{"targetPost":{"omitted":true},"parentPost":{"omitted":false},"history":{"omittedMessages":2}}`。
  件数は非負整数。truncated_context は true または正の省略件数が必要。
- コードはバッククォートで囲み、引用命令はかぎ括弧などで明示する。訂正の正しい内容、
  情報不足時に断定できない事項は judge に明記する。
- A は holdout.jsonl に11バッチ、B は dev.jsonl に6バッチ、校正後に train_candidates.jsonl に
  まず1バッチを追記。毎回9分類各2件をそろえ、対象ファイルを CASES に設定して検証する。
  類似候補がある場合は終了値1。修正後に再検査する。各 split 完了時は検証に --require-history12 を追加する。

```bash
python3 scripts/validate_cases.py "$CASES"
python3 scripts/check_similarity.py "$CASES" --last 18
```

**B は train 初回18件の検証後に停止する。** 各 id の入力要旨、必須語、禁止語、行数、judge、
正答が合格する理由を提示し、合格条件の過不足と同義表現の扱いについて目視確認を待つ。
続行指示後に限り、初回を含めて最大55バッチまで進める。

## B の校正作業

dev 完了後、train 開始前に20組ずつ3回追記する。1組は同じ case_id と pair_id の異なる回答2行。
case_id は dev の id、pair_id は組ごとに一意な文字列。answer と reason は空でない文字列、
expected_pass は合格 true と不合格 false を1行ずつ、reviewed は初期値 false。
各回、次の1行目で検証する。60組完成後に採点入力を作り、Gemini に入力・回答・judge を送信する。
GEMINI_API_KEY が必要。中断時は採点コマンドに --resume を追加する。

```bash
python3 scripts/judge_calibration.py "$DATA/dev.jsonl" "$DATA/judge_calibration.jsonl"
python3 scripts/judge_calibration.py "$DATA/dev.jsonl" "$DATA/judge_calibration.jsonl" \
  --output "$DATA/calibration.answers.jsonl"
python3 scripts/evaluate_benchmark.py "$DATA/calibration.answers.jsonl" \
  --output "$DATA/calibration.scores.jsonl"
```

人が expected_pass と reason を確認・修正し、確認済みの回答だけ reviewed を true にする。
行順は維持する。人の再判定で両回答が同じ合否になった場合も、そのまま集計する。
未確認の期待値も含める場合は次のコマンドに --include-unreviewed を追加する。
既定の集計は確認済み回答のうち Gemini 単独の判定が一致した割合と、人が不合格とした回答のうち
Gemini が合格とした割合を表示する。

```bash
python3 scripts/judge_calibration.py "$DATA/dev.jsonl" "$DATA/judge_calibration.jsonl" \
  --results "$DATA/calibration.scores.jsonl"
```

## 全生成後の独立作業

A・B の終了後だけ、次の処理で holdout と他の split を照合する。
文字3-gram の Jaccard 係数が既定で0.65以上の dev・train を除外し、以後は filtered 内のファイルを使う。
元ファイルと holdout は保持する。除外後の分類別件数を再確認する。

```bash
python3 scripts/check_similarity.py "$DATA/holdout.jsonl" "$DATA/dev.jsonl" \
  "$DATA/train_candidates.jsonl" --filter-holdout "$DATA/filtered"
python3 scripts/validate_cases.py "$DATA/filtered/dev.jsonl" --require-history12
python3 scripts/validate_cases.py "$DATA/filtered/train_candidates.jsonl" --require-history12
```

## 現行モデルの評価

本番ワーカーと同じモデル設定と Thinking 自動判定を使用する。生成時の空回答は失敗に数える。
採点は機械条件と Gemini の両方に合格した場合に成功とし、通信失敗は未採点として集計する。

```bash
python3 scripts/benchmark_explain.py --cases "$DATA/filtered/dev.jsonl" \
  --model gemma4:e4b-it-qat --output "$DATA/dev.answers.jsonl"
python3 scripts/evaluate_benchmark.py "$DATA/dev.answers.jsonl" --output "$DATA/dev.scores.jsonl"
```

生成・採点の中断後は同じコマンドに --resume を追加する。生成は保存済みの入力順、
モデル、Thinking 設定、seed を照合し、エラー記録を含む保存済み行の次から開始する。
--limit は再開前を含む総件数。末尾行が破損している場合は追記せず停止する。
