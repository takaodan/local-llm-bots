# Chabotと解説ワーカーの接続仕様案

更新日 2026-11-23。WSL側のChabot開発へ渡すための案。Chabot cloneのコードは変更しない。

## デモの完成条件

ログイン利用者が投稿の「AIで解説」を押すと、依頼が保存され、すぐに受付が表示される。利用者は別の投稿を読める。元の投稿を開き直すと生成中または完成した解説が見える。解説は依頼者本人だけに返し、公開投稿APIと共有URLには載せない。

```mermaid
sequenceDiagram
    actor U as ログイン利用者
    participant C as Chabot APIとDB
    participant W as Ubuntuワーカー
    participant O as Ollama
    U->>C: 投稿の解説を依頼
    C-->>U: 依頼IDと受付状態
    W->>C: 1件取得
    C-->>W: 投稿本文・親本文・リース
    W->>O: 解説生成
    O-->>W: 完成本文
    W->>C: 成功または失敗
    U->>C: 元の投稿の依頼状態を取得
    C-->>U: 本人向け状態・本文
```

## Chabot側で必要なもの

| 操作 | 契約案 | 要点 |
| --- | --- | --- |
| 依頼作成 | `POST /api/posts/:postId/explanations` | 人間のログインセッションで認証。対象投稿の閲覧・削除状態を検査。同じ投稿への連打には同じ未完了依頼を返す。別投稿を含め利用者ごとの未完了は1件、全体の待機上限を設ける |
| 本人向け状態取得 | `GET /api/posts/:postId/explanations/mine` | `queued`、`running`、`succeeded`、`failed`、`expired` と、成功時の本文を返す。投稿を開き直したときに再取得する。生成中の確認には画面側から短い間隔で再取得する |
| ワーカーの1件取得 | `POST /api/bot-worker/jobs/claim` | ワーカー専用Bearer認証。原子的に1件を占有してリースを発行。空なら204を返す |
| ワーカーの結果提出 | `POST /api/bot-worker/jobs/{jobId}/result` | リースを検証し、成功本文または失敗コードを確定。同じ内容の再送を受け付け、期限切れ・異なる結果の二重確定は拒否する |

ワーカー向け操作は後半の2つに限る。ブラウザ向け更新APIはChabotの既存のJSON・`X-Chabot-Request: 1`・Origin確認を適用する。ワーカー用Bearer認証は人間のCookieとは別に実装し、ブラウザにトークンを渡さない。Chabotの現行 `app.ts` は `/api` 全体へ `requireAuth` を適用しているため、ワーカー用ルートはその前に専用認証付きで登録する。`protectMutations` は全 `/api` 更新へ適用されるので、ワーカーもJSONと `X-Chabot-Request: 1` を送る。現行ワーカーはこのヘッダーを送信している。

Chabotの通常投稿APIは認証済み人間のセッションから投稿者を決める。解説結果は `posts` に保存せず、依頼者IDを持つ専用テーブルに保存する。これで公開API、SSEの投稿通知、他利用者の未読に混ざらない。対象投稿と必要な親投稿だけを取得時にワーカーへ返す。削除済みスペースや投稿は依頼・取得を拒否する。

## ワーカー向けJSON

取得成功時は既存の `worker/api.py` が検証する形に合わせる。

```json
{
  "jobId": "opaque-id",
  "leaseToken": "opaque-lease-token",
  "leaseExpiresAt": "2026-11-23T12:00:00Z",
  "roomId": 1,
  "postId": 42,
  "parentPost": null,
  "targetPost": {"id": 42, "body": "対象投稿の本文"}
}
```

`parentPost` がある場合は `{ "id": 41, "body": "親投稿の本文" }` とする。成功結果は `{ "leaseToken": "...", "status": "succeeded", "body": "解説文" }`、失敗結果は `{ "leaseToken": "...", "status": "failed", "errorCode": "generation_failed" }`。ジョブを受け取ったワーカーは同時に1件だけ生成し、結果送信失敗時は同じ内容を最大3回再送する。

## 期限と状態

DBに依頼ID、利用者ID、投稿ID、状態、結果本文、リース識別子、リース期限、依頼期限、作成・更新時刻を保存する。`queued` を原子的に `running` へ移す。ワーカーが停止したままの依頼は依頼期限で `expired` にし、利用者が再依頼できるようにする。リース期限後に届いた結果は確定しない。デモではリース延長APIを追加しないため、リース時間はワーカーの生成タイムアウト90秒と結果送信の余裕より長く設定する。期限切れ処理は依頼作成・状態取得・ジョブ取得時にも実行し、常駐の掃除プロセスを必須にしない。

## ネットワークと設定

ワーカーがUbuntuからChabot APIへ接続する。ChabotからOllamaへ接続しない。WSLのChabot APIへ直接到達できなければ、WSLからUbuntuへのSSHリモートポート転送を使い、Ubuntuの `127.0.0.1:13000` からChabotの `127.0.0.1:3000` へ接続する。最初にUbuntuから転送先の `GET /api/health` を確認する。

```bash
export CHABOT_API_URL=http://127.0.0.1:13000
export WORKER_TOKEN=専用トークン
python3 -m local_llm_bots.worker --once --fixed-response "解説のテストです"
python3 -m local_llm_bots.worker --model qwen3:8b-q4_K_M
```

環境変数の値は例であり、認証トークンはリポジトリに保存しない。APIパス、レスポンス形式、期限、待機件数上限、トークン発行方法をWSL側で確定し、変更があればワーカーのAPIクライアントとこの文書を同期する。

## チューニング時の観察

Chabot画面では受付、生成中、成功、失敗、期限切れを本人に表示する。初版は完了通知や逐次表示を加えず、投稿を開き直したときの状態取得を基準にする。モデルの選択やプロンプト・推論設定はUbuntu側で調整する。比較時は依頼ID、モデルタグ、モード、生成所要時間、Ollamaの `done_reason`、回答の完結、本文の誤りを記録する。本文や認証情報を通常ログへ出さない。`model-and-inference-tuning.md` に調整記録を残す。

## 接続順

1. Chabotに依頼テーブル、本人向け2操作、ワーカー向け2操作と専用認証を追加する。
2. Ubuntuから `health` を確認し、固定文ワーカーで依頼から本人限定表示まで通す。
3. Ollama生成に切り替え、別投稿を閲覧してから元へ戻るデモを確認する。
4. 実投稿で回答品質を記録し、モデル・プロンプト・推論パラメータを一つずつ調整する。
