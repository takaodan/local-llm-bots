# 投稿解説ワーカーの処理フロー

Chabotの開発環境で、利用者の解説依頼がUbuntu上のOllamaで処理されるまでの流れ。ここでいう「ジョブ」はDBに保存する依頼データであり、Webサーバー上に待機するプロセスではない。

```mermaid
sequenceDiagram
    actor U as 利用者
    participant B as ブラウザ
    participant A as Chabot API（Windows側開発環境）
    participant D as Chabot DB
    participant S as SSH転送（接続を維持）
    participant W as Ubuntuワーカー（1プロセス）
    participant O as UbuntuのOllama

    U->>B: 「AIで解説」を押す
    B->>A: POST /api/posts/:postId/explanations
    A->>D: 依頼を queued で保存
    A-->>B: 受付状態と依頼ID

    loop ワーカーが空いている間、約3秒おき
        W->>S: POST /api/bot-worker/jobs/claim
        S->>A: Bearerトークン付きで転送
        A->>D: 待機中の依頼を1件取得・占有
        D-->>A: ジョブ、runningへ更新
        A-->>S: ジョブまたは204（仕事なし）
        S-->>W: 応答を転送
    end

    opt ジョブを取得した場合
        W->>O: 投稿本文から解説を生成
        O-->>W: 解説本文または失敗
        W->>S: POST /api/bot-worker/jobs/{jobId}/result
        S->>A: 結果を転送
        A->>D: succeededまたはfailedを保存
        A-->>W: 受付結果（SSH転送経由）
    end

    B->>A: GET /api/posts/:postId/explanations/mine
    A->>D: 本人の依頼状態と結果を取得
    A-->>B: 状態と、成功時は解説本文
    B-->>U: 解説を表示
```

## 処理のポイント

- 専用のキューサーバーは使わず、ChabotのDBが依頼の状態を保持する。ブラウザへの受付応答は生成完了を待たない。
- ワーカーは空き時に約3秒間隔でジョブ取得APIを呼ぶ。取得操作はGETではなくPOSTで、1件を占有する。仕事がない場合、APIは204を返す。
- ワーカーは1プロセス内で1件ずつ処理する。Ollamaでの生成と結果提出が終わるまで次のジョブを取得しない。ワーカーを複数起動すれば、その分だけ並列処理になり得る。
- 開発環境のSSH転送は1本の接続を維持する。HTTPリクエストごとにSSHへログインし直す仕組みではない。転送が閉じるとAPIへ到達できず、ワーカーは失敗終了し、systemdが再起動を試みる。
- `WORKER_TOKEN` はワーカー専用APIのBearer認証に使う。Chabot側とUbuntu側に同じ値を設定し、ブラウザには渡さない。
- 解説結果は依頼者本人向けのAPIで取得する。公開投稿としては保存しない。

起動と疎通確認は [常駐運用](operations.md)、APIの入出力と期限は [接続仕様](chabot-worker-handoff.md) を参照。
