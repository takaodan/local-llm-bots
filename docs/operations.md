# 開発・本番ワーカーの運用

OS・GPU・Ollamaの導入とモデル常駐設定は [MLサーバー構築手順](server-setup.md) を参照。本書は構築後のワーカー導入・デプロイ・日常操作を扱う。

Ubuntu、Python 3.12以降、systemd、curl、Git、起動済みOllamaを前提とする。本番配置スクリプトはPythonの安全なtar展開機能を使用。ワーカー本体とはPython要件が異なる。実際の秘密値はGitへ追加しない。

## 構成

| 項目 | 開発 | 本番 |
| --- | --- | --- |
| systemd | ユーザーサービス `chabot-ai-worker-dev` | システムサービス `chabot-ai-worker-prod` |
| コード | 開発チェックアウト | `/opt/chabot-ai-worker-prod/current` |
| 実行ユーザー | 開発ユーザー | 非ログインの `chabot-ai-worker` |
| 設定 | `~/.config/local-llm-bots/dev.env` | `/etc/local-llm-bots/prod.env` |
| Chabot API | `http://127.0.0.1:13000` | `http://127.0.0.1:3000` |
| 起動 | 必要時だけ手動 | 確認後に自動起動を有効化 |

起動前に環境に対応するAPIポート、共有OllamaのURL、トークンの長さを検証し、設定の取り違え時は停止する。トークンは環境ごとに異なる値を用意する。

Ollamaは `http://127.0.0.1:11434` を共有。APIとトークンを分けることでジョブを分離する。GPU・VRAM・推論待ちは共有されるため、開発時の同時推論は本番の遅延要因になる。操作スクリプトは警告を表示するが、推論の排他制御や本番優先制御は行わない。

## 開発の導入

開発チェックアウトで通常ユーザーとして実行する。特殊文字や空白を含む配置先は未対応。

```bash
./scripts/install-worker-service.sh dev
# ~/.config/local-llm-bots/dev.env に開発専用トークンとモデルを設定
./scripts/manage-worker.sh dev start
./scripts/check-worker.sh dev
```

導入だけでは起動・自動起動しない。開発APIのSSH転送が必要な場合は、開発端末から次を実行する。`worker-host` は接続先のプレースホルダー。

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -R 127.0.0.1:13000:127.0.0.1:3000 worker-host
```

開発終了時は `./scripts/manage-worker.sh dev stop` を実行する。生成中の停止はジョブを中断するため、処理終了を待つ。HTTP要求の中断後もOllama側の処理がすぐ終了するとは限らない。

## 本番の初回導入と旧構成からの移行

以下は管理者がレビュー済みのスクリプトで実施する移行手順。配置と設定準備だけでは稼働サービスを変更しない。コミット版を配置する場合はmainへマージしてから取得する。リリース前の確認には以下の `--local` を使用できる。

```bash
git fetch origin
sudo ./scripts/install-worker-service.sh prod
```

新規導入では `/etc/local-llm-bots/prod.env` に本番トークンとモデルを設定する。`CHABOT_API_URL` は本番APIの3000番、`OLLAMA_URL` は共有Ollamaの11434番に固定。本番Nginxはワーカー専用APIを遮断するため、公開HTTPS URLは指定しない。

既存構成からの移行では、初回だけ旧設定をコピーして認証情報を保持する。以下は既存の `prod.env` を置き換えるため、両ファイルの内容を確認してから実行する。秘密値をターミナルやログへ出力しない。

```bash
sudo install -o root -g root -m 600 \
  ~/.config/local-llm-bots/chabot.env /etc/local-llm-bots/prod.env
```

処理中ジョブの完了を確認し、旧ユーザーサービスと開発ワーカーを停止する。旧構成で使っていた開発チェックアウトを更新する間も稼働コードが変わるため、移行時はコード更新前に旧サービスを停止する。

```bash
systemctl --user disable --now chabot-ai-worker.service
# 開発サービスを導入済みの場合
./scripts/manage-worker.sh dev stop
```

新しい本番コードを配置する。`<commit>` はCI成功とmainへの取り込みを確認した40桁のコミットID、`<repo>` は取得済みリポジトリの絶対パス。スクリプトはローカルの `origin/main` への包含を検証するが、CI結果やリモートの鮮度は検証しない。

```bash
sudo ./scripts/deploy-worker-prod.sh prod <commit> <repo>
sudo ./scripts/check-worker.sh prod
sudo ./scripts/manage-worker.sh prod enable
```

`check-worker.sh` はサービス、API、Ollama、モデルの導入を検査。ジョブ生成までは実施しないため、最後にWebから解説を1件依頼して完了を確認する。新規導入で旧サービスがない場合は、その停止操作は不要。

## 更新・切り戻し

本番の配置先はroot所有で、ワーカーと通常ユーザーは書き込み不可。`.git`を含めず、モデル・設定もコードとは別に保持する。本番フォルダで `git pull` は行わない。

1. 開発チェックアウトでリモートを取得し、CI成功済みのmainコミットを選択。
2. 開発ワーカーを止め、本番の処理中ジョブが終わるのを確認。
3. `readlink /opt/chabot-ai-worker-prod/current` で現在のコミットを記録。
4. `sudo ./scripts/deploy-worker-prod.sh prod <commit> <repo>` で更新。
5. 本番の疎通確認とWebからの解説依頼を確認。

配置中も旧コードを保持し、停止後に `current` を原子的に置換する。起動失敗時は直前の配置への復旧を試行。起動後のAPI認証失敗や生成失敗までは自動復旧しない。その場合は直前のコミットを同じ配置コマンドで指定して戻す。旧版もmainに含まれている必要がある。`current` はrootだけが更新できるが、管理者の誤操作を完全に防ぐものではない。

## 状態・ログ・モデル変更

本番の管理・確認は呼び出し時に `sudo` を指定する。開発は通常ユーザーで実行し、`sudo` は使用しない。管理スクリプト内部では権限昇格しない。

```bash
./scripts/manage-worker.sh dev status
sudo ./scripts/manage-worker.sh prod logs
```

モデル変更は次の順で実施する。

1. 変更先モデルの取得・スキャン・品質検証を実施
2. 対象環境の設定ファイルのみを編集
3. ワーカーを再起動して反映（開発: `./scripts/manage-worker.sh dev restart`、本番: `sudo ./scripts/manage-worker.sh prod restart`）

開発と本番で異なるモデルを使うとロード切り替えやメモリ消費が増えるため、小容量GPUでは同じモデルを基本とする。

旧環境の設定・サービスは復旧のため保持し、移行後に不要と確認できた段階で整理する。専用ユーザーやCDの方針は [本番構成](production-deployment.md) を参照。

## 未コミットコードでの本番確認

リモート取得やcommitなしで、MLサーバー上の開発コードを本番へコピーする。

```bash
sudo ./scripts/deploy-worker-prod.sh prod --local "$PWD"
sudo ./scripts/check-worker.sh prod
```

コピー元は指定リポジトリの `local_llm_bots/`。Pythonファイルだけをコピーし、キャッシュ・設定・モデル・Git情報は含めない。リンクは拒否する。配置先は `/opt/chabot-ai-worker-prod/releases/local-<日時>/` で、ファイルのハッシュを `release.json` に保存する。編集を止めた状態でコピーし、コピー中にソースを変更しない。コピー完了後の開発側編集は配置済みコードへ影響しない。

本番設定は既存の `prod.env` を保持。配置後に本番サービスを再起動するため、処理中ジョブの完了を先に確認する。配置前は旧ワーカーと開発ワーカーを停止。配置が完了したら開発ワーカーを起動し、2系統を確認できる。本番DBへ接続するため、画面での確認操作も本番データに反映される。

### 2ワーカー・2ブラウザの確認

1. 初回導入手順で本番サービスと `prod.env`、開発サービスと `dev.env` を準備。APIのポートとトークンを環境別に設定。
2. 旧サービスを停止・自動起動解除し、上記 `--local` で本番を配置・起動。
3. 開発端末からAPI用SSH転送を開き、`./scripts/manage-worker.sh dev start` と `./scripts/check-worker.sh dev` を実行。
4. 本番の `sudo ./scripts/check-worker.sh prod` も成功することを確認。
5. 開発ブラウザの通常の開発URLから解説を依頼し、開発ログだけで処理されることを確認。
6. 生成終了後、本番ブラウザのSSH転送経由HTTPSから解説を依頼し、本番ログだけで処理されることを確認。
7. 終了後は開発ワーカーを停止。旧サービスを再起動しない。

ログは `./scripts/manage-worker.sh dev logs` と `sudo ./scripts/manage-worker.sh prod logs` で分けて確認する。GPUは共有のため、ブラウザからの生成依頼は順番に行う。モデルも同じものを指定するとロード切り替えを減らせる。

ローカル配置版へ戻す場合は、処理終了後に本番を停止し、rootで `current` を保持済みのリリースへ原子的に付け替えて起動する。現時点ではローカル配置版を選ぶ専用rollbackコマンドは未実装。

## 2026-11-30の動作確認

- 開発・本番の両サービスが同時に稼働し、それぞれのジョブ処理終了を確認
- 開発・本番のブラウザ、およびPC・モバイルでAI回答の表示を確認
- Windowsからの開発API用13000番転送で認証成功を確認
- 切り分け用13001・13002番の待ち受け終了を確認

開発側の401は、MLへ接続したVS CodeがWindowsの3000番を本番APIへ転送していたことが原因。該当転送の停止後、開発ワーカーが復旧した。Windowsの3000番を開発API用に保ち、MLへのVS Code接続で3000番転送を復元しない。

本番サービスの自動起動は検証時点で無効。必要な場合は `sudo ./scripts/manage-worker.sh prod enable` で別途有効化する。稼働中であることと自動起動の有効化は別の状態として確認する。

## 開発ワーカーの評価ログ

開発設定の `WORKER_EVALUATION_LOG` に保存先を指定すると、生成ごとにJSONLを記録する。設定後は開発ワーカーを再起動する。

```ini
WORKER_EVALUATION_LOG=/path/to/private/dev-evaluation.jsonl
```

記録対象は、時刻、ジョブID、モデル、実際に渡したプロンプトと文脈、生成設定、回答、生成時間・トークン数、生成成功・失敗。`status` は生成処理の状態で、Chabotへの結果送信成功を意味しない。本文が空などOllama呼び出し内の検証で失敗した場合は、回答本文を取得できずエラーの記録のみとなる。

本文を含むため開発時に限定して有効化し、評価終了後は設定を外して再起動する。認証トークンは記録対象に含めない。ファイルは所有者のみ読み書き可能な権限で作成し、5MiBでローテーション、過去3ファイルを保持する。保存先はワーカーごとに分け、既存ファイルを使う場合も所有者だけが読める権限を設定する。

評価時は `job_id` と時刻でワーカーの運用ログと照合し、`messages` の入力に対して `answer` が直接答えているか、文脈の欠落・繰り返し・事実の作り足しがないかを確認する。`settings` とシステムプロンプトも保存されるため、調整前後の条件を確認できる。秘密値や個人情報を含む記録をGitへ追加しない。
