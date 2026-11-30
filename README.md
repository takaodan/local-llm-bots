# local-llm-bots

Ollamaとの会話・投稿解説を試すCLIと、解説ジョブを処理するワーカーを含むPythonプロジェクトです。

## 構成

```text
local_llm_bots/
├── model/       Ollama呼び出しと解説用プロンプト
├── worker/      ジョブAPI通信と処理ループ
├── cli/         会話・解説を手動で試すCLI
├── __main__.py  従来の会話CLI起動口
└── explain.py   従来の解説CLI起動口
scripts/         単発の接続確認
tests/           OllamaやジョブAPIを使わないテスト
docs/            ワーカー仕様と調整記録
```

ワーカーの構成とAPI契約案は [仕様書](docs/worker-spec.md)、WSL側へ渡す内容は [接続仕様](docs/chabot-worker-handoff.md)、モデル選択・プロンプト・推論パラメータの調整と積み残しは [調整記録](docs/model-and-inference-tuning.md)、ベンチマーク生成からGemini採点までの再現手順は [評価手順](docs/benchmark-evaluation.md) を参照してください。モデルの学習・評価コードを追加するときは、実行時に使う `model/` と分けて配置します。

## 実行

常駐サービスの導入・確認は [運用手順](docs/operations.md)、本番の配置と実行ユーザーの分離方針は [本番デプロイの予定構成](docs/production-deployment.md) を参照してください。

Python 3.9以降と、起動済みのOllama、`gemma3:4b` モデルが必要です。Pythonの外部パッケージは使いません。

```bash
python3 -m local_llm_bots --message "こんにちは"
python3 -m local_llm_bots
```

対話モードでは `/clear` で履歴を消去し、`/exit` で終了します。接続先は `--base-url`、モデルは `--model`、タイムアウト秒数は `--timeout` で変更できます。

送信履歴を確認する場合だけ `--debug` を付けます。履歴の本文が標準エラー出力に表示されるため、個人情報を含む会話やログの共有時は注意してください。

## 解説ワーカー

API接続前に解説文体を試す場合は、次のコマンドを使います。通常の会話CLIとは異なり、ワーカーと同じ生成指示を使います。

既定の `--mode auto` は「〜について」「〜を評価して」「〜の技術力は？」などの文末から対象評価を選びます。`--mode evaluate` で対象評価、`--mode explain` で要旨と技術的理由の解説を指定できます。

```bash
python3 -m local_llm_bots.explain "この投稿は何を述べていますか"
python3 -m local_llm_bots.explain --parent "親投稿の本文" "対象投稿の本文"
python3 -m local_llm_bots.explain --model qwen3:8b-q4_K_M "対象投稿の本文"
python3 -m local_llm_bots.explain --stats "今日の晩御飯なにがいい？"
```

ワーカーを使う場合は、接続先と専用トークンを環境変数で設定します。まず固定文でAPI疎通を確認できます。

```bash
export CHABOT_API_URL=http://127.0.0.1:13000
export WORKER_TOKEN=専用トークン
python3 -m local_llm_bots.worker --once --fixed-response "解説のテストです"
python3 -m local_llm_bots.worker
```

`--once` はジョブ取得を1回だけ試します。通常は空き時に3秒間隔で取得を続けます。`OLLAMA_URL` と `OLLAMA_MODEL` で生成先とモデルを変更できます。ジョブ取得・結果送信のAPIは仕様案であり、接続先に実装されるまで通信できません。トークンをリポジトリやログへ保存しないでください。

依頼から結果表示までの流れは [処理フロー](docs/worker-flow.md)、Ubuntuでの常駐起動、初回設定、疎通確認は [運用手順](docs/operations.md) を参照してください。

解説生成ではQwen3系モデルの思考出力を無効にします。出力上限で本文が途中終了した場合は失敗として扱います。モデル名は `ollama list` に表示されるタグを指定してください。

## テスト

Ollamaを起動せずに実行できます。

```bash
python3 -m unittest discover -s tests
```

## 測定記録

応答時にモデル、リクエスト全体の秒数、生成速度を表示します。比較する際はモデル名、質問、会話ターン数、計測日時、速度を一緒に記録してください。

## ベンチマーク評価

ベンチマーク回答をGemini Developer APIで採点できます。APIキーは環境変数で渡し、JSONLをローカルファイルに保存してから採点します。

```bash
python3 scripts/benchmark_explain.py --model qwen3.5:4b --thinking off
export GEMINI_API_KEY=取得したAPIキー
python3 scripts/evaluate_benchmark.py "<表示された回答ファイル>" --anonymize
```

Gemini無料枠では投稿本文・回答などの送信内容がGoogleの製品改善に使用される場合があります。社外秘情報や個人情報を含むデータを送らず、公開・匿名化済みの評価データだけを使ってください。`--anonymize` はメールアドレス、URL、@ユーザー名、電話番号の形式を置換しますが、氏名や本文から推測できる個人情報までは検出しません。

評価は逐次実行し、既定で全API呼び出しの開始間を15秒空けます。行ごとの評価だけでなく、再試行や予備モデルへの切替もRPMを消費するため、同じ間隔制御を適用します。429、5xx、一時的な通信エラーには最大5回の指数バックオフで再試行し、サーバーの `Retry-After` があれば優先します。503は5秒を初期待機として指数バックオフします。429または503の再試行を使い切った場合に備え、`--fallback-model` を複数回指定できます。候補モデル名と無料枠の利用可否はアカウントや時期で変わるため、AI Studioで確認して指定してください。

```bash
python3 scripts/evaluate_benchmark.py "<表示された回答ファイル>" \
  --model gemini-3.8-flash \
  --fallback-model gemini-3.5-flash-lite \
  --fallback-model gemini-2.5-flash-lite \
  --anonymize
```

無料枠のRPM・TPM・RPDはモデルやプロジェクトで異なり、最新の上限は [AI StudioのRate limits](https://aistudio.google.com/rate-limit) で確認してください。間隔と再試行回数は `--interval` と `--retries` で調整できます。

このスクリプトは依存を増やさないGemini REST APIを使います。既存のOpenAIクライアントを使う場合は、Geminiの [OpenAI互換API](https://aistudio.google.com/docs/openai) も利用できます。評価スコアは自動採点の参考値として扱ってください。

回答は `benchmarks/<モデル名>/` に開始日時付きで自動保存し、採点結果も同じディレクトリへ保存します。保存先は標準エラーに表示します。既存ファイルは上書きしません。

## 開発・本番ワーカー

導入・確認スクリプトは `dev` または `prod` の指定が必須です。開発はユーザーサービス、本番は専用ユーザーのシステムサービスとして分離し、Ollamaは共有します。

```bash
./scripts/install-worker-service.sh dev
./scripts/manage-worker.sh dev start
./scripts/check-worker.sh dev
```

本番の導入と旧サービスからの移行は [運用手順](docs/operations.md) を参照してください。導入スクリプトだけでは本番の起動・切り替えを行いません。
