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

ワーカーの構成とAPI契約案は [仕様書](docs/worker-spec.md)、WSL側へ渡す内容は [接続仕様](docs/chabot-worker-handoff.md)、モデル選択・プロンプト・推論パラメータの調整と積み残しは [調整記録](docs/model-and-inference-tuning.md) を参照してください。モデルの学習・評価コードを追加するときは、実行時に使う `model/` と分けて配置します。

## 実行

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
