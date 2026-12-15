# 構造化ジョブ v2

Chabotとlocal-llm-botsで共有する契約。ワーカーの新形式対応を先に反映し、その後Chabotの014マイグレーションとAPIを反映する。

- schemaVersionは2
- kindはexplanationまたはfollowup。明示されたkindを優先する
- targetPostは元投稿のidとbody
- parentPostは実際の親投稿のidとbody。存在しなければnull
- questionは今回の質問全文。explanationではnull
- historyは古い順のroleとcontentの配列。roleはuserまたはassistant。今回の質問は含めない
- truncationはtargetPost、parentPost、historyごとの省略情報
- 本文は空欄判定だけtrimを使い、保存・送信では原文を維持する

## 上限と省略

元投稿1400バイト、親投稿600バイト、履歴3000バイト、履歴の各発言1200バイト、最大6発言をUTF-8で制限する。今回の質問は240文字までの全文を優先する。これは厳密なトークン数ではなく、入力量を制限するためのバイト上限。

各本文のoriginalBytes、retainedBytes、omitted、cutを渡す。cutは省略なしのnull、行境界のline、巨大な一行の文字境界のcharacter。省略は末尾側。履歴のomittedMessagesは除外した古い発言数で、messagesは送信履歴のindexと各発言の省略情報を持つ。

## 保存と移行

最新ジョブのconversation_historyに成功した過去の質問と回答を発言順に引き継ぐ。初回解説の回答はassistant発言として保持する。失敗・再試行・同じ依頼の再送では履歴を追加しない。最新ジョブの保持期限は従来どおり完了から7日。会話要約は今回追加しない。

旧ジョブは従来の本文判定を使い、親投稿IDと対象投稿IDが同じ旧追加質問形式も認識する。旧ジョブの連結済みprevious_contextから役割を推測して履歴へ変換しない。既存ワーカーに新形式を配信する互換性はないため、ワーカーを先に更新する。

## 取得時のネゴシエーション

新ワーカーはclaimのJSONにschemaVersion=2を指定する。指定のない旧ワーカーには旧追加質問形式を返す。新ワーカーもschemaVersionのない旧サーバー応答を受け付ける。移行期間は旧形式と新形式が混在できる。

画像対応ワーカーはclaimのJSONに `supportsImages: true` を指定する。

## 画像添付の拡張

- `targetPost` および `parentPost` に `images` 配列（1投稿あたり最大2件）を含められる。各要素は `id`（必須）と任意の `mimeType`（`image/webp` / `image/png` / `image/jpeg`）・`width`・`height`・`sizeBytes` を持つ。
- `images` が1件以上ある投稿では `body` に空文字または `null` を許容する。`history` には画像を含めない。
- ワーカーは `GET /api/bot-worker/jobs/{jobId}/images/{imageId}`（`Authorization: Bearer <token>`）から画像バイナリを取得し、メモリ上でのみBase64化して推論に使う。ローカルディスクや評価ログへ画像本体を保存しない。
- 追加質問（`followup`）時も、履歴へ画像を重複させず元投稿のコンテキストメッセージにのみ1回添付する。
