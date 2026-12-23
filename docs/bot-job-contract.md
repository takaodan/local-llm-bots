# 構造化ジョブ v2

Chabotとlocal-llm-botsで共有する契約。ワーカーの新形式対応を先に反映し、その後Chabotの014マイグレーションとAPIを反映する。

- `schemaVersion` は `2`
- `kind` は `explanation` または `followup`。明示された `kind` を優先する
- `targetPost` は元投稿の `id` と `body`
- `parentPost` は実際の親投稿の `id` と `body`。存在しなければ `null`
- `question` は今回の質問全文。`explanation` では `null`
- `history` は古い順の `role` と `content` の配列。`role` は `user` または `assistant`。今回の質問は含めない
- `truncation` は `targetPost`、`parentPost`、`history` ごとの省略情報
- 本文は空欄判定だけ trim を使い、保存・送信では原文を維持する

## 上限と省略

元投稿 1,400 バイト、親投稿 600 バイト、履歴 3,000 バイト、履歴の各発言 1,200 バイト、履歴件数は既定で最大 6 発言（`claim` で `maxHistoryMessages: 12` を指定した場合は最大 12 発言）を UTF-8 で制限する。今回の質問は 240 文字までの全文を優先する。これは厳密なトークン数ではなく、入力量を制限するためのバイト上限。

各本文の `originalBytes`、`retainedBytes`、`omitted`、`cut` を渡す。`cut` は省略なしの `null`、行境界の `line`、巨大な一行の文字境界の `character`。省略は末尾側。履歴の `omittedMessages` は除外した古い発言数で、`messages` は送信履歴の `index` と各発言の省略情報を持つ。

## 保存と移行

最新ジョブの `conversation_history` に成功した過去の質問と回答を発言順に引き継ぐ。初回解説の回答は `assistant` 発言として保持する。失敗・再試行・同じ依頼の再送では履歴を追加しない。最新ジョブの保持期限は従来どおり完了から 7 日。会話要約は今回追加しない。

旧ジョブは従来の本文判定を使い、親投稿 ID と対象投稿 ID が同じ旧追加質問形式も認識する。旧ジョブの連結済み `previous_context` から役割を推測して履歴へ変換しない。既存ワーカーに新形式を配信する互換性はないため、ワーカーを先に更新する。

## 取得時のネゴシエーション

新ワーカーは `claim` の JSON に `schemaVersion: 2` を指定する。指定のない旧ワーカーには旧追加質問形式を返す。新ワーカーも `schemaVersion` のない旧サーバー応答を受け付ける。移行期間は旧形式と新形式が混在できる。

- 履歴件数を拡張するワーカーは `claim` の JSON に `maxHistoryMessages: 12` を指定する（未指定時の既定上限は 6 発言）。
- 画像対応ワーカーは `claim` の JSON に `supportsImages: true` を指定する。

## 画像添付の拡張

- `targetPost` および `parentPost` に `images` 配列（1投稿あたり最大2件）を含められる。各要素は `id`（必須）と任意の `mimeType`（`image/webp` / `image/png` / `image/jpeg`）・`width`・`height`・`sizeBytes`（ワーカー側の取得上限は 1件あたり 5 MiB）を持つ。
- `images` が1件以上ある投稿では `body` に空文字または `null` を許容する。`history` には画像を含めない。
- ワーカーは `GET /api/bot-worker/jobs/{jobId}/images/{imageId}`（`Authorization: Bearer <token>`）から画像バイナリを取得し、メモリ上でのみBase64化して推論に使う。ローカルディスクや評価ログへ画像本体を保存しない。
- 追加質問（`followup`）時も、履歴へ画像を重複させず元投稿のコンテキストメッセージにのみ1回添付する。
