# 解説ワーカーの常駐運用

Ubuntu上の `~/projects/local-llm-bots` を対象とする。Python 3.9以降、systemdユーザーサービス、curl、起動済みのOllamaと使用するモデルが必要。

依頼の保存から生成・結果表示までの流れは [処理フロー](worker-flow.md) を参照。

## 初回導入

```bash
cd ~/projects/local-llm-bots
bash scripts/install-worker-service.sh
```

初回は `~/.config/local-llm-bots/chabot.env` を権限600で作成して終了する。ファイルに `WORKER_TOKEN`（Chabot側と同じ32文字以上の値）を設定し、`CHABOT_API_URL` と `OLLAMA_MODEL` を確認してから同じスクリプトを再実行する。既存の環境ファイルは上書きしない。実トークンはGitへ追加しない。

2回目の実行でサービスを配置し、systemdへ読み込ませ、有効化して起動する。ログアウト後も継続させる場合は一度 `loginctl enable-linger "$USER"` を実行する。権限や環境によって管理者の設定が必要な場合がある。

サービスの `WorkingDirectory` は `~/projects/local-llm-bots` に固定している。別の場所へ配置する場合はテンプレートと導入スクリプトを合わせて変更する。

## 開発用API接続

以下の `worker-host` は説明用のSSH接続先エイリアス。各環境のSSH設定に合わせて置き換える。

開発環境では、Windows PowerShellで次の転送を開いておく。転送が閉じるとワーカーはAPI通信で終了し、systemdが10秒後に再起動を試みる。

```powershell
ssh -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -N -R 127.0.0.1:13000:127.0.0.1:3000 worker-host
```

Windows側のSSH転送はこの導入スクリプトの管理対象外。

## 同一サーバー上の本番API接続

Chabotを `compose.ml.yaml` で同じサーバーに配置する場合、`CHABOT_API_URL=http://127.0.0.1:3000` を設定する。ワーカーはホスト上からAPIへ直接接続するため、開発用のSSH転送は不要。`WORKER_TOKEN` はChabot側の `ML_WORKER_TOKEN` と一致させる。

本番Nginxはワーカー専用APIへの外部アクセスを遮断するため、ブラウザ用のHTTPS URLをワーカーの接続先に指定しない。専用ユーザーやリリース単位の配置へ移行する予定は [本番デプロイの予定構成](production-deployment.md) を参照。

### 開発環境でポート転送が競合したとき

`127.0.0.1:13000` が待ち受け中でも `/api/health` がタイムアウトし、ワーカーがAPI通信エラーで再起動を繰り返す場合は、VS Code Dev Containerのポート転送設定と上記のSSH転送が競合していないか確認する。今回、VS Code側の転送を手動停止しても設定情報が残り、Dev Containerをリビルドすると競合が解消した。転送方法を1つに揃え、Dev Containerをリビルドした後に `bash scripts/check-worker.sh` で接続を再確認する。

## 確認と運用

チェックには指定モデルの導入有無も含む。モデルのロードや生成は行わない。

`python3 -m local_llm_bots.explain --stats "質問本文"` で生成を診断できる。本文は標準出力、モデル・判定モード・終了理由・総時間とロード時間（ナノ秒）・入力と出力のトークン数はJSONで標準エラーへ表示する。

```bash
bash scripts/check-worker.sh
systemctl --user status chabot-ai-worker.service
journalctl --user -u chabot-ai-worker.service -n 30 --no-pager
```

チェックはサービスがactiveであること、Chabotの `/api/health` とOllamaの `/api/tags` に接続できることを確認する。ジョブの取得、モデルによる生成、結果提出までは確認しない。導入後や更新後は、画面からテスト依頼を作り、本人向け結果が `succeeded` になることも確認する。常駐中に `--once` を実行すると、同じキューを取得する別ワーカーになる。

環境ファイルを変更したら `systemctl --user restart chabot-ai-worker.service` で反映する。テンプレートを変更したら、処理中のジョブがないことを確認してから導入スクリプトを再実行する。スクリプトは既存サービスを再起動する。

停止は `systemctl --user stop chabot-ai-worker.service`、再開は `systemctl --user start chabot-ai-worker.service`。常駐を解除する場合は `systemctl --user disable --now chabot-ai-worker.service` を使う。lingerは他のユーザーサービスにも影響するため、この操作では変更しない。
