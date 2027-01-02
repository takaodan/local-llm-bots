# local-llm-bots

**VRAM 6 GB の低スペックサーバーで実用的なローカル LLM 推論基盤を動かす**  
Ollama では扱いづらい「速度・文脈・推論精度」を制御する、単体 CLI／常駐ワーカープロジェクト。

> [!TIP]
> 👉 **チューニング実測レポート**: [**低スペックサーバーで実用的なローカルLLM推論基盤を動かす**](docs/local-llm-tuning-presentation.md)

### 素の `ollama run` との違い（導入メリット）

とくに **応答速度・長文の文脈維持・推論精度** が大きく向上します。

- **応答速度が大幅に向上**: 通常時は思考を省き **1〜6 秒台** で完結（素の既定は最大 48.8 秒待ち）。
- **長文・履歴の取りこぼしを解消**: 16K 拡張＋事前トークン予算管理で、履歴 12 件の正答率が **4/8 → 8/8** に向上。
- **推論・厳密制約の精度が向上**: 証明や制約タスクのみ自動で思考オンへ切替。6 行以内の素数証明を論理破綻なく完結（素の既定は 9 行超過＋破綻）。
- **回答の完結率・品質が安定**: 出力枠とプロンプトの最適化で完結率 **13/15 → 15/15**、10 問自動採点 **3.97 → 5.00/5**。
- **連続追加質問の高速化**: 可変メタデータ除外＋`LLAMA_ARG_SWA_FULL=1` 併用で、追加質問の入力処理を **最大 97.7% 短縮**（[詳細検証](docs/kv-cache-and-swa-tuning-20261221.md) / [Ollama Issue #20078 報告](https://github.com/ollama/ollama/issues/20078#issuecomment-7884336924)）。

---

## なぜ低スペックサーバーでローカル LLM を動かすのか

AI エージェントの普及で、クラウド API のトークン課金は急増しています。

- **トークン消費の爆発**: 履歴・ツール連携・再試行で 1 タスクの消費が数倍〜数十倍に。
- **ローカルとクラウドの使い分け**: 高頻度な解説・要約は固定費のローカル LLM へ逃がす。
- **低コスト導入**: 高価な GPU を使わず（GTX 1060 6GB）実用速度を出せば、導入障壁を最小化できる。

| ワークロード | 実行先 | 役割 |
| --- | --- | --- |
| 投稿解説・要約・一次判定・社内質問応答 | **ローカル LLM（固定費）** | 高頻度タスクのトークン課金をゼロに抑える |
| モデル比較の自動採点（LLM-as-a-Judge） | クラウド API（Gemini API 等） | 検証時のみトークンを投入し、評価を効率化 |
| 高度な設計判断・未知の複雑推論 | クラウド大規模 LLM | 最高精度が必要な場面にコストを集中 |

---

## 実測ハイライト（GeForce GTX 1060 6GB / Ollama）

| 指標 | チューニング前 | チューニング後 | 改善内容 |
| --- | --- | --- | --- |
| **GPU 配置率** | 77〜86%（CPU オフロード発生） | **100% GPU（全 43 層）** | 4bit QAT 小型モデル（`gemma4:e4b-it-qat`）選定 |
| **生成速度** | 13.9〜17.0 tok/s（8B/9B） | **30.0〜30.1 tok/s** | **約 1.8 倍高速化**（短文応答 1.6〜6.0 秒） |
| **モデルロード待ち** | 7.08〜7.58 秒 | **0.001 秒** | `OLLAMA_KEEP_ALIVE=-1` で全体約 41% 短縮 |
| **KV キャッシュ消費** | 128 MiB（`f16` / 4K） | **68 MiB（`q8_0` / 4K）** | Flash Attention ＋ `q8_0` で **約 47% 削減** |
| **コンテキスト長・履歴精度** | 4,096 / 履歴 6 件（正答 4/8） | **8,192〜16,384 / 履歴 12 件（8/8）** | **4 倍拡張**（KV +102 MiB）・全問正答 |
| **解説の正常完結率** | 13 / 15（上限 350） | **15 / 15（上限 1,024〜1,536）** | 事前トークン予算管理・条件付き Thinking |
| **自動採点スコア（10 問）** | 3.97 / 5（`gemma3:4b`・旧設定） | **5.00 / 5（`gemma4:e4b-it-qat`・現行）** | Gemini 3.5 Flash-Lite 採点（参考値）＋人手照合 |

> 詳細な計測条件・検証プロセス・境界対策（Silent Truncation 対策等）は [チューニング実測レポート](docs/local-llm-tuning-presentation.md) を参照してください。

---

## システム構成

```mermaid
flowchart LR
    API["アプリケーション API / DB"]
    W["常駐 AI ワーカー<br/>(Python / systemd)"]
    O["共有 Ollama<br/>(GTX 1060 6GB)"]
    API <-->|"ジョブ取得・結果提出"| W
    W <-->|"推論リクエスト<br/>(HTTP /api/chat)"| O
```

```text
local_llm_bots/
├── model/       Ollama 呼び出しと解説・評価用プロンプト
├── assistant/   対話用の内部 API、人格・知識の読み込み、SSE 配信
├── integrations/chabot/  ジョブ API 通信、入力検証、リース期限の解析
├── worker/      トークン予算管理、解説生成、処理ループ
├── cli/         会話・解説を手動で試す CLI
├── __main__.py  会話 CLI 起動口
└── explain.py   解説 CLI 起動口
scripts/         ベンチマーク生成・Gemini 自動採点・サービス管理スクリプト
tests/           Ollama や外部 API を使わずに実行できるユニットテスト
docs/            チューニング実測レポート・詳細検証・仕様書・運用手順
```

---

## ドキュメント一覧

| カテゴリ | ドキュメント | 内容 |
| --- | --- | --- |
| **総覧** | [低スペックサーバー向けローカル LLM チューニング実測レポート](docs/local-llm-tuning-presentation.md) | 背景・段階的なチューニング・定量成果の全体像 |
| **詳細検証** | [KV キャッシュ保護・SWA 設定・長時間／画像耐久検証（2026-12-21）](docs/kv-cache-and-swa-tuning-20261221.md) | 16K 統一・`followup` キャッシュ改善・`SWA_FULL=1`・1,660 推論耐久実測 |
| **詳細検証** | [コンテキスト拡張・KV キャッシュ・境界検証（2026-12-13）](docs/worker-inference-results-20261213.md) | `num_ctx` 16K・`q8_0`・Silent Truncation の実測 |
| **詳細検証** | [Gemma 4 推論・制約遵守の検証（2026-12-10）](docs/gemma4-reasoning-verification-20261210.md) | 素数の無限性証明（6 行以内）による条件付き Thinking 検証 |
| **評価手順** | [ローカル LLM のベンチマーク評価](docs/benchmark-evaluation.md) | 10 問生成と Gemini Developer API 自動採点の手順 |
| **対話 AI** | [内部 API 仕様](docs/assistant-api.md) / [運用・連携の引き継ぎ](docs/assistant-handoff.md) | 人格設定、常駐サービス、認証と会話履歴の確認 |
| **仕様・設計** | [ワーカー仕様](docs/worker-spec.md) / [処理フロー](docs/worker-flow.md) / [接続仕様](docs/chabot-worker-handoff.md) | ジョブ API 契約・入力予算・システム間連携 |
| **仕様・設計** | [リファクタリング方針と検証計画](docs/refactoring-plan.md) / [変更前後の構成図](docs/refactoring-plan.md#変更前後の構成) | 責務の分離、利用先との互換性、変更前後の比較手順 |
| **運用・配備** | [運用手順](docs/operations.md) / [本番デプロイ構成](docs/production-deployment.md) / [依存関係更新・脆弱性監査](docs/dependency-security.md) | `dev`/`prod` 分離、systemd 常駐管理、疎通確認、Dependabot・依存監査運用 |

---

## クイックスタート

Python 3.9 以降と起動済みの Ollama（推奨モデル: `gemma4:e4b-it-qat`、軽量確認用: `gemma3:4b`）があれば、外部パッケージのインストールなしで動作します。

対話・解説 CLI、ワーカー、`scripts/check_ollama.py`、通常の解説ベンチマークの既定値と環境変数は次のとおりです。

| 項目 | 既定値 | 環境変数 | CLI 引数（優先） |
| --- | --- | --- | --- |
| モデル | `gemma4:e4b-it-qat` | `OLLAMA_MODEL` | `--model`（`check_ollama.py` を除く） |
| コンテキスト長 | 16,384 トークン | `OLLAMA_NUM_CTX` | — |
| 接続先 | `http://127.0.0.1:11434` | `OLLAMA_URL` | 対話 CLI は `--base-url`、解説 CLI・ワーカーは `--ollama-url` |

CLI 引数、環境変数、既定値の順に優先します。環境変数が空白のみの場合は既定値を使います。

素の `ollama run` の 16K 統一および Gemma 4（SWA）での追加質問キャッシュ再利用を有効化するには、Ollama サービス側で [16K・SWA 用の追加設定](deploy/systemd/ollama-context.conf) を使います。別モデルの実行や境界試験は常駐ランナーが入れ替わる可能性があります。

### 1. 対話・単発解説 CLI

```bash
# 対話 CLI（/clear で履歴消去、/exit で終了、--debug で送信履歴確認）
python3 -m local_llm_bots --message "こんにちは"
python3 -m local_llm_bots --think --message "三角形の内角の和を証明してください"
python3 -m local_llm_bots

# ワーカーと同じプロンプトで単発解説・評価を確認
python3 -m local_llm_bots.explain "この投稿は何を述べていますか"
python3 -m local_llm_bots.explain --parent "親投稿の本文" "対象投稿の本文"
python3 -m local_llm_bots.explain --model gemma4:e4b-it-qat --stats "キャッシュと履歴圧縮の違い"
```

- `--mode auto`（既定）で投稿解説（`explain`）と質問・評価（`evaluate`）を自動判定します。
- 対話 CLI は Gemma 4・Qwen 3・Qwen 3.5 系で通常は思考を無効にし、出力上限を 1,024 にします。`--think` で思考を有効にすると上限は 2,048 です。上限で途中終了した応答は履歴に追加しません。
- 解説 CLI とワーカーでは思考対応モデル（`qwen3` / `qwen3.5` / `gemma4` 系）は通常時 `think=false` とし、推論・証明・厳密制約が必要な依頼のみ自動で `think=true` へ切り替えます。

### 2. 常駐解説ワーカーの起動

```bash
export CHABOT_API_URL=http://127.0.0.1:<api-port>
export WORKER_TOKEN=<専用トークン>
export OLLAMA_MODEL=gemma4:e4b-it-qat
export OLLAMA_NUM_CTX=16384

# 固定文での API 疎通確認（1 回のみ取得）
python3 -m local_llm_bots.worker --once --fixed-response "解説のテストです"

# 常駐ループ開始（空き時は 3 秒間隔でポーリング）
python3 -m local_llm_bots.worker
```

systemd サービスとして `dev`（ユーザーサービス）と `prod`（専用ユーザーのシステムサービス）を分離運用する場合は、管理スクリプトを使用します（詳細は [運用手順](docs/operations.md) を参照）。

```bash
./scripts/install-worker-service.sh dev
./scripts/manage-worker.sh dev start
./scripts/check-worker.sh dev
```

### 3. ユニットテスト

Ollama や外部 API を起動せずに実行できます。

```bash
python3 -m unittest discover -s tests
```

---

## ベンチマーク生成と Gemini API 自動採点

同一 10 問をローカルモデルで生成し、Gemini Developer API（REST API・外部依存なし）で自動採点できます。

```bash
# 1. ローカルモデルで 10 問生成（benchmarks/<モデル名>/ 配下へ自動保存）
OLLAMA_NUM_CTX=16384 python3 scripts/benchmark_explain.py \
  --model gemma4:e4b-it-qat \
  --thinking off

# 2. Gemini API で自動採点（履歴に残らないよう対話入力）
read -s -p "Gemini API key: " GEMINI_API_KEY && echo
export GEMINI_API_KEY
python3 scripts/evaluate_benchmark.py "<生成された回答JSONL>" \
  --model gemini-3.5-flash-lite \
  --interval 15 \
  --anonymize
```

- **安全性**: `--anonymize` でメール・URL・`@ユーザー名`・電話番号形式をマスクします。社外秘や個人情報を含むデータは無料枠へ送信しないでください。
- **レート制限対策**: 既定で全 API 呼び出し間に 15 秒間隔（`--interval 15`）を置き、429 / 5xx 時は最大 5 回の指数バックオフと `--fallback-model` 切替に対応しています。
- 評価スコアは一次スクリーニング用の参考値とし、最終判断では原文と回答・採点理由を人手で照合します（詳細は [評価手順](docs/benchmark-evaluation.md) を参照）。
