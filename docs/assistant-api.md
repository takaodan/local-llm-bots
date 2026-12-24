# 対話アシスタントの内部API

Python標準ライブラリとOllamaを使う検証用サービス。既存のジョブワーカーと独立して起動し、依頼時だけ推論を実行する。履歴の保存や定期的なモデル確認は行わない。

## ローカルで試す

リポジトリのルートで実行。既存のモデル設定は `OLLAMA_MODEL`、`OLLAMA_URL`、`OLLAMA_NUM_CTX` から取得する。未設定時は共通モジュールの既定値を使う。

```bash
export ASSISTANT_PERSONA_DIR=examples/personas/default
python3 -m local_llm_bots.assistant --ask 'こんにちは'
export ASSISTANT_API_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
python3 -m local_llm_bots.assistant
```

CLIは本文を標準出力、計測値を標準エラーに出力。CLIのタイムアウトは通信待ちに適用する。HTTPの同時推論制限はCLIには適用されない。

接続確認は同じトークンを環境に設定した別の端末から実行する。

```bash
curl -N -H "Authorization: Bearer $ASSISTANT_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"こんにちは"}]}' \
  http://127.0.0.1:11500/chat
```

## 人格と設定

[設定比較と技術資料の利用例](assistant-evaluation.md)では、同じ質問列で出力上限と温度を比較する。

サンプルを参考に、公開可能なUTF-8の資料だけをリポジトリ外へ配置する。
起動時に必須の `system.md` を先頭に置き、任意の `knowledge/` 直下の `*.md` をファイル名順に読み込む。隠しファイル、シンボリックリンク、下位ディレクトリは対象外であり、変更の反映には再起動が必要となる。

旧構成から移行する場合は、直下の `system.md` を残したまま、人格ディレクトリ直下にある `profile.md`、`projects.md`、`skills.md`、`faq.md` を `knowledge/` へ移動する。読み込み順を固定したい場合は `01_profile.md` のように連番を付ける。

全ファイルを毎回入力に含めるため、資料は短く保つ。16K設定では日本語の資料が合計約5,000文字に達すると履歴や質問に使える余裕が少なくなる。各ファイルの上限は32 KiBで、入力全体にもUTF-8バイト数に基づく予算を適用する。

[設定例](../deploy/assistant.env.example)の出力上限は128トークン、温度は0.6。以下の値は起動時に設定する。

| 環境変数 | 既定値 | 設定範囲 |
|---|---:|---|
| `ASSISTANT_THINK` | false | true / false |
| `ASSISTANT_MAX_HISTORY` | 6 | 最新の質問を除く0〜20の偶数 |
| `ASSISTANT_MAX_INPUT_CHARS` | 300 | 1〜2,000文字 |
| `ASSISTANT_MAX_ASSISTANT_CHARS` | 1000 | 1〜4,000文字 |
| `ASSISTANT_MAX_BODY_BYTES` | 16384 | 1〜65,536バイト |

各上限に収まっても、合計が入力予算を超える場合は受け付けない。
思考対応モデルで `ASSISTANT_THINK=true` を指定すると、思考用の出力も生成予算を消費する。本文が出る前に上限へ達する場合は、`ASSISTANT_NUM_PREDICT=1024` と `ASSISTANT_TIMEOUT=90` を目安に調整する。なお、CLIとSSEには回答本文と計測値のみを返す。

## 接続仕様

- `GET /health` は認証不要でプロセスの稼働のみを返す。Ollamaへの通信は発生しない。
- `POST /chat` は内部用Bearer認証、UTF-8のJSON、Content-Lengthが必要。本文は既定で最大16 KiB。チャンク転送による入力には非対応。
- 入力キーは `messages` のみ。各要素は `role` と `content` のみ。userから始め、assistantと交互に並べ、userで終える。既定では最長7件。userは各300文字以内、assistantは各1,000文字以内。クライアント由来の履歴は信頼しない。
- 400は入力不正、401は認証失敗、413はサイズ超過、415は形式不正、503は推論中。推論はサービス1プロセスにつき1件。HTTP接続は最大8件で超過分は接続終了。
- 応答は `text/event-stream`。空行までを1イベントとして処理する。本文はプレーンテキストで表示する。

```text
event: delta
data: {"content":"こんにちは"}

event: done
data: {"reason":"stop","ttft_ms":150,"eval_count":10,"load_duration_ms":0.6,"prompt_eval_cached_count":0}

```

`reason` が `length` の場合は出力上限で終了。TTFTは推論要求開始から最初の空でない本文までの時間で、子プロセスの起動時間やブラウザへの転送時間は含まない。Ollamaが返さなかった計測値は省略する。
途中失敗は `event: error` と `data: {"code":"generation_failed"}` または `timeout` で終了。doneを受信できなかった応答は未完了として扱う。

## 配置と運用

ユーザーサービスの稼働確認と接続障害の切り分けは[運用・連携の引き継ぎ](assistant-handoff.md)を参照する。

[systemd設定例](../deploy/systemd/llm-assistant.service)はコードを `/opt/local-llm-bots` に配置した場合の例。
人格ファイルは動的サービスユーザーから読み取り可能にし、トークンを含む環境ファイルは管理者のみ読み取り可能にする。
共通設定ファイルには上記のモデル関連3変数だけを記載し、既存ワーカーの実効値と一致することを確認する（ワーカーの認証情報は共有しない）。

標準ライブラリのHTTPサーバーは内部検証用であり、外部には直接公開しない。Webバックエンドと中継経路では次の点を守る。

- Webバックエンド側でレート制限、接続期限、障害時の代替応答を実装する
- コンテナからは専用ブリッジのホスト側アドレスにバインドして通信元を制限し、ブラウザには内部トークンを渡さない
- 中継側は応答バッファリングを無効化し、ブラウザ切断を上流へ伝播する
- 1接続につき1要求とし、要求送信後に送信側だけを閉じても応答を継続する。受信EOF後は直後と無通信時の約2秒ごとに接続確認用のSSEコメントを送るため、中継側ではコロンで始まるコメント行を無視する（完全切断の検出は書き込み失敗まで遅れる場合がある）

HTTPでは推論通信を子プロセスに分離し、接続終了や期限超過で子プロセスを終了して上流ソケットを解放する。
全体の期限は既定45秒で、思考無効時は初回本文の待ち時間をさらに最大40秒に制限する（中継側にはこれより長い期限を設ける）。
Ollama側での生成停止時刻やChabotとの競合は、別途実機で確認する。
