# MLサーバー構築手順

UbuntuサーバーにChabot本番・開発／本番ワーカー・共有Ollamaを準備する初回手順。日常のコード配置・起動操作は [運用手順](operations.md) を使用する。稼働済みサーバーでは未設定の項目だけを適用し、再起動は処理中ジョブがない時間に実施する。

## 1. OS・管理接続・必要ツール

Python 3.12以降を提供するUbuntuを使用し、通常の管理ユーザーとSSH接続を準備する。秘密鍵と接続先固有の情報はリポジトリへ保存しない。

```bash
sudo apt update
sudo apt install python3 git curl openssh-server
python3 --version
free -h
```

本番の配置は管理者権限、ワーカーの実行は後述の専用ユーザーで行う。SSHの接続確認を済ませてから次へ進む。

## 2. GPUドライバ

GPUに対応するNVIDIAドライバを [Ubuntu公式手順](https://ubuntu.com/server/docs/how-to/graphics/install-nvidia-drivers/) で導入し、必要な再起動を行う。GPU世代によって対応するドライバが異なるため、最新番号を一律に指定しない。既に正常動作している場合は再導入不要。

```bash
nvidia-smi
```

GPU名・VRAM容量が表示されることを確認する。OS・ドライバ・後述のOllamaのバージョンは、環境の構成記録として保持する。

## 3. Ollamaの導入と常駐設定

[OllamaのLinux導入手順](https://docs.ollama.com/linux) に従ってインストールする。初回は公式スクリプトを取得・確認してから実行する。

```bash
curl -fsSL https://ollama.com/install.sh -o /tmp/ollama-install.sh
less /tmp/ollama-install.sh
sh /tmp/ollama-install.sh
sudo systemctl enable --now ollama.service
ollama --version
```

Ollamaは開発・本番で1サービスを共有。サービス本体を直接編集せず、次で追加設定を作成する。

```bash
sudo systemctl edit ollama.service
```

```ini
[Service]
Environment="OLLAMA_HOST=127.0.0.1:11434"
Environment="OLLAMA_KEEP_ALIVE=-1"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_NUM_PARALLEL=1"
Environment="OLLAMA_FLASH_ATTENTION=1"
Environment="OLLAMA_KV_CACHE_TYPE=q8_0"
Environment="OLLAMA_NO_CLOUD=1"
```

通常の保存先は `/etc/systemd/system/ollama.service.d/override.conf`。ループバック限定で接続を受け、初回ロード後は未使用時間によるモデル解放を行わない。VRAMは待機中も使用する。APIからの `keep_alive` 指定はサーバー設定より優先されるため、モデルの検証ツールでも意図しない上書きを避ける。

```bash
# リポジトリのルートから、既存の override.conf を保持して 16K 設定を追加
sudo install -D -m 0644 deploy/systemd/ollama-context.conf \
  /etc/systemd/system/ollama.service.d/90-local-llm-context.conf
sudo systemctl daemon-reload
sudo systemctl restart ollama.service
systemctl is-active ollama.service
systemctl show ollama.service -p Environment --value | tr ' ' '\n' | grep '^OLLAMA_CONTEXT_LENGTH='
curl -fsS http://127.0.0.1:11434/api/tags
```

追加設定の `OLLAMA_CONTEXT_LENGTH=16384` は素の `ollama run` など、長さを指定しない要求に適用される。環境変数と API 応答を確認する。再起動で既存のモデルは一度解放される。

## 4. モデルの準備と常駐確認

取得元・モデルの版を確認して導入する。モデル追加時は [改善タスク](inference-tuning.md) の検証方針も参照する。以下は採用モデルを `gemma4:e4b-it-qat` とする例。

```bash
ollama pull gemma4:e4b-it-qat
curl -fsS http://127.0.0.1:11434/api/generate \
  -H 'Content-Type: application/json' \
  -d '{"model":"gemma4:e4b-it-qat","stream":false}'
ollama ps
```

空の生成要求で事前ロードする。`ollama ps` でGPU配置と常駐状態を確認し、依頼なしで5分を超えても残ることを確認する。必要に応じて再リクエストの `load_duration` も比較する。

無期限常駐でも、OllamaやOSを再起動すると再ロードが必要。上記の事前ロードは手動手順であり、起動時の自動ロードは未実装。初回利用の待ち時間も避ける場合は、再起動後に事前ロードする。

### 共有ランナーの再利用確認

既存の dev.env と prod.env はテンプレート更新後も自動で変わらない。モデルと長さの 2 項目だけを確認し、両方とも `OLLAMA_MODEL=gemma4:e4b-it-qat`、`OLLAMA_NUM_CTX=16384` に揃える。ファイルを変更した場合だけ該当ワーカーの再起動が必要。

```bash
grep -E '^OLLAMA_(MODEL|NUM_CTX)=' ~/.config/local-llm-bots/dev.env
sudo grep -E '^OLLAMA_(MODEL|NUM_CTX)=' /etc/local-llm-bots/prod.env

# 事前ロード後に各経路を順番に確認
pgrep -x llama-server
python3 scripts/check_ollama.py
python3 -m local_llm_bots.explain --stats "検索速度の測定を開始した。"
ollama run gemma4:e4b-it-qat "短く挨拶してください"
pgrep -x llama-server
ollama ps
```

同じプロセス ID、モデル、CONTEXT 16384、100% GPU が維持されることを確認する。再ロードが疑われる場合は各コマンドの前後で ID とロード時間を比較する。別モデルやコンテキスト境界試験の実行時はランナーが切り替わり得る。追加設定だけを戻すには `90-local-llm-context.conf` を設定ディレクトリの外に退避し、ジョブ停止中に daemon-reload と再起動を行う。

## 5. Chabot本番とワーカーの準備

1. Docker Engine・Composeを導入し、`docker compose version` を確認。導入方法は [Docker公式手順](https://docs.docker.com/engine/install/ubuntu/) を使用する。
2. Chabotリポジトリの `deploy/ml/DEPLOYMENT.md` に従い、本番DB・API・Nginx・証明書を準備。本番APIの `http://127.0.0.1:3000/api/health` が正常であることを確認。
3. `local-llm-bots` の開発チェックアウトを通常ユーザー所有で用意する。ワーカーはPython標準ライブラリだけを使用。
4. [運用手順](operations.md) に従い、`install-worker-service.sh dev/prod` でサービス・設定ファイルを準備し、本番コードを配置して起動。

| 項目 | 開発 | 本番 |
| --- | --- | --- |
| 実行 | 通常ユーザーのsystemd | 専用ユーザーのシステムsystemd |
| API | 開発PCへのSSH転送 `127.0.0.1:13000` | サーバー内 `127.0.0.1:3000` |
| 設定 | `~/.config/local-llm-bots/dev.env` | `/etc/local-llm-bots/prod.env` |
| トークン | 開発APIと一致する専用値 | 本番APIと一致する別の専用値 |

両ワーカーの `OLLAMA_URL` は `http://127.0.0.1:11434`。Ollamaの `OLLAMA_KEEP_ALIVE` はワーカーの設定ファイルに書かない。本番コードの所有権と配置構成は [本番構成](production-deployment.md) を参照。

## 6. 起動・ブラウザ・再起動後の確認

リポジトリ直下で確認する。開発はPC側のAPI・SSH転送を先に起動する。

```bash
sudo ./scripts/check-worker.sh prod
./scripts/check-worker.sh dev
sudo ./scripts/manage-worker.sh prod enable
```

開発・本番のブラウザから順番に解説を依頼し、回答表示まで確認する。本番の確認操作は本番DBへ保存される。Windows経由の開発転送を使う場合、VS CodeのML向け3000番転送がWindowsの開発API用3000番を占有していないことも確認する。

計画したサーバー再起動後にOllamaと本番ワーカーの自動起動、APIのDB接続、回答生成を確認する。開発ワーカーは手動起動、開発PCのSSH転送も別途必要。モデル事前ロードの有無を区別して確認する。

構築後のモデル変更・デプロイ・ログ確認は [運用手順](operations.md)、精度・速度・RAM／VRAMの計測と調整は [推論チューニング](inference-tuning.md) に記録する。

参考：[Ollamaの環境変数・モデル常駐設定](https://docs.ollama.com/faq)。
