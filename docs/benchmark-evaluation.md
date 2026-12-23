# ローカルLLMのベンチマーク評価

更新日 2026-11-30

## 評価の流れ

同じ10件をローカルモデルに回答させ、回答JSONLをGemini Developer APIで採点する。生成と採点は別工程。

### 1. 回答を生成

```bash
python3 scripts/benchmark_explain.py --model qwen3.5:4b --thinking off
python3 scripts/benchmark_explain.py --model gemma3:4b --thinking default
```

- **保存先**: 標準エラーに表示される。既定の保存先は `benchmarks/<モデル名>/<生成開始日時>_thinking-<設定>.answers.jsonl`（日時は実行環境のタイムゾーン付き・マイクロ秒単位）。`--output` で保存先を指定できるが、既存ファイルは上書きしない。
- **手順内のプレースホルダー**: 以降の `<回答ファイル>` は生成時に表示されたパス、`<採点ファイル>` は採点時に表示されたパスへ置き換える。
- **`--thinking` の指定**: `default`、`on`、`off` から選択する。`default` はワーカーの既定設定（`qwen3`・`qwen3.5`・`gemma4` 系では通常時無効、推論・厳密制約が必要な依頼のみ有効）を使用する。モデルを比較するときは Thinking 設定などの条件を揃える。

生成結果は1行につき1件のJSONLである。10行あり、`error` や空の `answer` がないことを確認する。

```bash
wc -l "<回答ファイル>"
rg -n '"error"|"answer": ""' "<回答ファイル>"
```

### 2. APIキーを設定

キーを履歴に残さないよう、対話入力で環境変数へ設定する。

```bash
read -s -p "Gemini API key: " GEMINI_API_KEY
echo
export GEMINI_API_KEY
```

### 3. Geminiで採点

Gemini 3.5 Flash-Liteで採点する例。Gemmaを採点するときは入力・出力ファイルを差し替える。

```bash
python3 scripts/evaluate_benchmark.py "<回答ファイル>" \
  --model gemini-3.5-flash-lite \
  --interval 15 \
  --anonymize
```

採点結果は入力と同じディレクトリへ、回答の開始日時と採点モデル名を含む `*.evaluated.jsonl` として保存する。同じ条件の再採点は `--output` で別名を指定する。過去の日時不明データは、元のファイル名のまま各モデルのディレクトリに保存する。

採点項目は `directness`（直接性）、`faithfulness`（投稿への忠実さ）、`clarity`（明瞭さ）、`completeness`（完結性）、各0〜5点。`overall` は4項目の平均。

### 4. 件数と平均点を確認

```bash
python3 - <<'PY'
import json
from pathlib import Path

lines = Path("<採点ファイル>").read_text(encoding="utf-8").splitlines()
rows = [json.loads(line) for line in lines if line.strip()]
scored = [row for row in rows if "gemini_evaluation" in row]
errors = [row for row in rows if "evaluation_error" in row]
print(f"rows={len(rows)} scored={len(scored)} errors={len(errors)}")
if scored:
    average = sum(row["gemini_evaluation"]["overall"] for row in scored) / len(scored)
    print(f"overall_average={average:.2f}/5")
PY
```

## レート制限とエラー時の動作

`--interval` は行ごとの採点、リトライ、予備モデルへの切替を含む全API呼び出しに適用される。既定値は15秒。429・5xx・通信エラーは最大5回再試行し、503は5秒を初期待機として指数バックオフする。応答に `Retry-After` があればその時間を優先する。

再試行上限後に別モデルを試す場合は `--fallback-model` を追加する。429/503のときだけ次候補へ進み、成功したモデル名は `gemini_evaluation_model` に記録される。

```bash
python3 scripts/evaluate_benchmark.py "<回答ファイル>" \
  --model gemini-3.8-flash \
  --fallback-model gemini-3.5-flash-lite \
  --interval 15 --anonymize
```

利用可能なモデルとRPM/RPDはGoogle AI Studioのプロジェクト別Rate limits表示に合わせる。日次枠に達したモデルは、間隔を空けても枠のリセットまで使えない場合がある。

## 今回の結果

2026-11-27に同じ10件を各1回生成し、Gemini 3.5 Flash-Liteで採点した結果。参考値として扱う。

| ローカルモデル | 採点 | 平均点 | 結果ファイル |
| --- | ---: | ---: | --- |
| `qwen3.5:4b`（Thinking off） | 10/10 | 4.84/5 | `benchmarks/qwen3.5-4b/evaluated-qwen35-4b-flash-lite.jsonl` |
| `gemma3:4b`（default） | 10/10 | 3.97/5 | `benchmarks/gemma3-4b/evaluated-gemma3-4b-flash-lite.jsonl` |

Geminiの採点理由にも誤りや揺れがある。実際にGemmaの企業評価回答では忠実性の問題を指摘した一方、Qwenの同種の根拠不明な評価には高得点を付けた。点数だけで比較せず、回答本文と理由を照合する。

## データの扱い

Gemini無料枠へ送信した投稿文と回答はGoogleの製品改善に使われる場合がある。社外秘や個人情報を含むデータは送らない。`--anonymize` はメール、URL、`@ユーザー名`、電話番号らしい文字列を置換するが、氏名や文脈から分かる情報は残る可能性がある。出力JSONLにも元の投稿文と回答が入るため、ファイルの共有・公開前に確認する。

## 評価JSONLの出力例

以下は実際のGemma評価結果から、JSONLの1行を示した例。`post` と `answer` は表示用に省略。

```json
{"post":"…","expected":"explain","mode":"explain","model":"gemma3:4b","thinking":"default","answer":"…","seconds":12.92,"gemini_evaluation":{"directness":5,"faithfulness":4,"clarity":5,"completeness":5,"overall":4.8,"rationale":"投稿の主題に直接答えつつ、切り替えの背景について分かりやすく補足説明がなされているため。"},"gemini_evaluation_model":"gemini-3.5-flash-lite","evaluation_seconds":0.79}
```
