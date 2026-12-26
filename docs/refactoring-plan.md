# リファクタリング方針と検証計画

解説ワーカー、対話アシスタント、CLI で共通の処理を再利用し、変更の影響を追いやすくする。
利用先との互換性と、これまでに調整した回答品質・推論性能を各段階で確認する。

## 変更前後の構成

開始時点の `331876a` と、第5段階のローカル変更を含む構成を比較する。
解説処理に関係するファイルを抜粋した。第6段階以降の配置候補は「設計の方向性」に記載する。

### 変更前（331876a）

```text
local_llm_bots/
├── model/
│   ├── prompts.py       モード判定・プロンプト構築
│   └── ollama.py        推論リクエスト・応答検証
└── worker/
    ├── api.py           ジョブ通信・入力検証
    ├── runner.py        実行管理・入力予算・推論・再試行・計測集計
    └── evaluation_log.py  評価ログの保存
```

### 変更後（第5段階）

```text
local_llm_bots/
├── model/
│   ├── explanation.py   新規  投稿・画像・履歴・ジョブの型と生成設定
│   ├── routing.py       新規  モード・思考の要否・話題の判定
│   ├── prompt_templates.py  新規  システム指示・補足文・省略通知
│   ├── prompts.py       変更  投稿・履歴・画像をメッセージに組み立て
│   └── ollama.py        変更  通常応答とストリームの検証を共通化
├── integrations/chabot/
│   ├── api.py           移動  ジョブ取得・画像取得・結果送信
│   └── validation.py    新規  投稿・履歴・リース期限の検証
└── worker/
    ├── api.py           変更  従来のインポート経路を維持
    ├── runner.py        変更  実行管理・推論・再試行・リース残時間の確認
    ├── context.py       新規  出力枠の決定・入力の見積もり・履歴調整
    ├── metrics.py       新規  試行ごとの計測値抽出・合計の算出
    └── evaluation_log.py  維持  評価ログの保存
```

### 第3段階で分離したジョブ通信と検証

```mermaid
flowchart TB
    subgraph old["変更前"]
        R1["worker/runner.py"] --> W1["worker/api.py<br/>通信と検証"]
        T1["旧形式の呼び出し元"] --> W1
    end
    subgraph current["変更後"]
        R2["worker/runner.py"] --> A["chabot/api.py<br/>WorkerApi"]
        R2 -->|"期限の解析"| V["chabot/validation.py<br/>parse_lease_expiry・validate_job"]
        A -->|"取得したジョブの検証"| V
        T2["既存のベンチマーク"] --> W2["worker/api.py<br/>互換用の公開窓口"]
        W2 --> V
        W2 --> A
    end
```

| 変更前 | 第3段階の定義場所 |
|---|---|
| `worker/api.py` の `WorkerApi`、`ApiError` | [chabot/api.py](../local_llm_bots/integrations/chabot/api.py) |
| `validate_job()` 内の対象投稿・親投稿の個別チェック | [chabot/validation.py](../local_llm_bots/integrations/chabot/validation.py) の `_validate_post_content()` |
| `validate_job()` 内の v2 の質問・履歴・省略情報の検証 | 同ファイルの `_validate_v2_context()` |
| `validate_job()` と `process_one()` の日時変換 | 同ファイルの `parse_lease_expiry()` |

### 第4段階で分離した判定と定型文

変更前は `model/prompts.py` がモードの選択、定型文の管理、メッセージの組み立てを担っていた。
変更後も CLI やベンチマークから同じ関数を呼び出せる。以下の矢印は参照先を示す。

```mermaid
flowchart TB
    W["worker/runner.py"] -->|"モードと思考設定"| R["model/routing.py"]
    W -->|"選択済みのモード"| P["model/prompts.py"]
    C["CLI・ベンチマーク"] -->|"従来の入口"| P
    P -->|"モード・話題の判定"| R
    P -->|"定型文"| T["model/prompt_templates.py"]
    H["worker/context.py"] -->|"履歴の省略通知"| T
```

| 調整したい内容 | 第4段階の定義場所 |
|---|---|
| 解説・評価・追加質問の選択 | [routing.py](../local_llm_bots/model/routing.py) の `resolve_job_mode()`、`resolve_mode()`、`is_evaluation_request()` |
| 一般的な話題、歴史・推移への該当、思考の要否 | 同ファイルの `is_general_topic()`、`is_historical_topic()`、`requires_thinking()` |
| システム指示、画像の補足、履歴省略の通知 | [prompt_templates.py](../local_llm_bots/model/prompt_templates.py) の各定型文 |
| 投稿の区切り、履歴・質問の順序、画像の添付位置 | [prompts.py](../local_llm_bots/model/prompts.py) の `post_messages()`、`structured_followup_messages()`、`attach_images()` |

### 第5段階で共通化した Ollama の応答検証

[ollama.py](../local_llm_bots/model/ollama.py) の内部で、通常生成とストリーミング生成が同じ検証関数を使う。
リクエスト作成は変更前から `_chat_request()` に集約されている。

```mermaid
flowchart TB
    subgraph old5["変更前"]
        B1["generate()"] --> B2["通常応答の検証"]
        S1["generate_stream()"] --> S2["各チャンクと回答全体の検証"]
    end
    subgraph new5["変更後"]
        B3["generate()"] --> V["共通の検証関数<br/>JSON オブジェクト・本文・空回答"]
        S3["generate_stream()"] --> V
        B3 --> BD["単一応答の完了確認"]
        S3 --> SD["エラー・完了フラグ・途中切断の確認"]
    end
```

| 変更前に両関数で行っていた処理 | 変更後の関数 | ストリームでの確認時点 |
|---|---|---|
| JSON オブジェクトか確認 | `_response_object()` | 空行を除く各行の読み取り後 |
| 本文の型を確認して取得 | `_response_content()` | 本文が一度届いた後も全チャンクで確認 |
| 空回答を許容できるか判定 | `_validate_output()` | 完了時に、それまでの本文と終了理由を確認 |

最終チャンクの本文が空でも、先に本文を受け取っていれば回答は有効。
完了チャンクを呼び出し元へ渡す前に上流接続を閉じる順序も維持した。

### 解説生成の呼び出し関係

ワーカー、解説 CLI、ベンチマークはいずれも `runner.generate_explanation()` を呼び出す。
図の矢印は主な呼び出し先を示す。緑色は新しく処理を移したファイルを表す。設定と型を定義する `model/explanation.py` は処理の経路に含めていない。

```mermaid
flowchart TB
    subgraph before["変更前"]
        B["runner.py<br/>generate_explanation()"]
        B --> BC["runner.py 内の関数<br/>入力予算・履歴調整"]
        B --> BO["ollama.py<br/>generate()"]
        B --> BM["runner.py 内<br/>計測・集計・再試行判断"]
    end
    subgraph after["変更後"]
        A["runner.py<br/>generate_explanation()"]
        A --> AC["context.py<br/>入力予算・履歴調整"]
        A --> AO["ollama.py<br/>generate()"]
        A --> AM["metrics.py<br/>計測値の抽出・集計"]
        A --> AR["runner.py 内の関数<br/>再試行の上限・指示文"]
    end
    style AC fill:#d1fae5,stroke:#047857,color:#064e3b
    style AM fill:#d1fae5,stroke:#047857,color:#064e3b
```

### 機能から関数を探す

| 機能 | 変更前の定義場所 | 第5段階の定義場所 |
|---|---|---|
| 出力上限を決める | `runner.py` | [context.py](../local_llm_bots/worker/context.py) の `output_limit()` |
| 画像を含む入力を見積もる | `runner.py` | `context.py` の `estimate_message_tokens()`、`estimate_input_tokens()`、`IMAGE_TOKEN_BUDGET` |
| 古い履歴を削り、指示を加える | `runner.py` | `context.py` の `fit_context()`、`add_user_instruction()` |
| 試行ごとの計測値を取り出す | `generate_explanation()` 内に記述 | [metrics.py](../local_llm_bots/worker/metrics.py) の `attempt_metrics()` と `METRIC_KEYS` |
| 再試行を含めて集計する | `runner.py` | `metrics.py` の `aggregate_metrics()` |
| 再試行の上限と指示文を決める | `generate_explanation()` 内に記述 | [runner.py](../local_llm_bots/worker/runner.py) の `retry_limit()`、`retry_instruction()` |
| リース残時間を確認する | `process_one()` で生成開始前に算出 | `runner.py` の `remaining_lease()` で各画像の取得前と入力調整後にも確認 |
| 生成設定を管理する | 記録用の辞書と推論引数に設定値を記述 | 第1段階で `runner.py` に `GenerationOptions` を導入し、第2段階で [explanation.py](../local_llm_bots/model/explanation.py) に移動 |
| 投稿・履歴・ジョブの構造を示す | 各関数で辞書のキーを参照 | `explanation.py` に `Image`、`Post`、`HistoryMessage`、`ExplanationInput`、`WorkerJob` を定義 |

例えば、履歴をどこまで残すかは `context.py`、出力上限に達した後の再試行は `runner.py` で確認できる。
投稿の型は `explanation.py` にまとまった。受信した値の検証は `chabot/validation.py` の `validate_job()` が担う。

## 維持する動作

| 対象 | 変更前後で確認する項目 |
|---|---|
| [ワーカー](worker-spec.md) | ジョブ取得・結果送信の形式、旧形式と v2 の解釈、リース期限、画像の順序 |
| [アシスタント](assistant-api.md) | 認証、入力制限、HTTP ステータス、SSE のイベント順と内容、切断時の推論停止 |
| CLI・[運用](operations.md) | 起動コマンド、引数、環境変数と優先順位、標準出力・標準エラー、終了コード、systemd の起動方法 |
| 推論 | メッセージの順序と本文、履歴の省略位置、画像の添付先、思考モード、生成設定、再試行条件 |
| [ベンチマーク](benchmark-evaluation.md) | 入力、採点基準、JSONL の項目・単位、欠測値とゼロの区別、試行別と合計の計測値 |

障害対応で意図的に挙動を変える場合は、対象条件と期待結果を回帰テストに残す。
プロンプトや推論設定の調整は別の変更に分け、性能差の原因を追えるようにする。

## 設計の方向性

外部 API のデータ変換、Bot ごとの判断、推論エンジンとの通信を分ける。
共通化するのは複数の呼び出し元で意味と動作が一致する処理に限る。
例えば、ワーカーとアシスタントで入力予算の見積もり方が異なるため、計算式を一律に置き換えない。

| 配置候補 | 担当する処理 |
|---|---|
| `core/` | メッセージ、生成設定、計測値など複数の機能が利用する型と処理 |
| `integrations/chabot/` | ジョブ API 通信、形式の検証、外部フィールド名から内部の型への変換 |
| `bots/explanation/` | 投稿の分類、思考モードの判定、プロンプト構築、履歴調整、再試行 |
| `bots/assistant/` | 人格と知識の読み込み、対話履歴の検証、回答イベントの生成 |
| `providers/` | Ollama のリクエスト作成、通常応答とストリームの検証、通信エラーの変換 |
| `worker/`・`assistant/`・`cli/` | 既存の起動経路、ジョブの実行管理、HTTP・SSE 配信、端末入出力 |
| `benchmarking/` | 計測、実行条件の記録、集計、結果の保存。実験固有の条件は各スクリプトに残す |

この表は将来の候補。まず既存のパッケージ内で関数や型を分け、再利用先が明確になった段階で移す。
既存のインポート経路は移行中も維持する。Python 3.9 以降と標準ライブラリを前提に、
設定や投稿には必要に応じて `dataclass` を使う。別の推論エンジンの実装は今回の範囲に含めない。

## 進める順序

| 段階 | 作業 | 主な確認点 |
|---|---|---|
| 1 | ワーカーの入力予算、計測、再試行を分離し、通信切断と画像取得中の期限切れに対応 | 正常時の送信本文と計測値、異常時の失敗通知、期限後の推論・送信の抑止 |
| 2 | 投稿・画像・履歴・生成設定の型を整理 | 必須項目、欠落と空値、画像だけの投稿、設定の既定値 |
| 3 | Chabot 固有の検証と変換を API 境界に集約 | 旧形式と v2 の入力、追加質問、結果送信の契約 |
| 4 | プロンプト本文、モード判定、組み立てを分離 | メッセージの完全一致、追加質問で再利用できる先頭部分、画像順 |
| 5 | Ollama 通信と応答検証の共通部分を抽出 | 通常生成、ストリーム完了、空回答、上限到達、切断時の解放 |
| 6 | ベンチマークの計測と保存を共通化 | 同じ入力を旧版・新版で集計した結果、既存の採点処理との互換性 |
| 7 | 実モデルで利用経路を通した総合比較 | 回答品質、速度、キャッシュ、メモリ、長時間動作 |

## 各段階の検証手順

1. 変更前のコミット、作業差分、入力、実行条件を記録する。変更前後で別の出力先を用意し、過去の結果を保持する。
2. 両方で `python3 -m unittest discover -s tests` を実行し、失敗とスキップの理由を確認する。
3. 固定応答で通常生成、再試行、長い履歴、入力上限、画像付き投稿を比較する。
   Ollama への送信本文はバイト単位で照合し、戻り値と計測項目も比較する。意図しない差が出たら次の変更を重ねず、原因を切り分ける。
4. 推論に影響する変更は、利用先と計算資源を分離できる環境で実モデルを比較する。
   [稼働元](assistant-handoff.md)を確認し、共有サービスの再起動やキャッシュの消去を避ける。
   モデルの識別子と量子化、Ollama の版、ハードウェア、コンテキスト長、思考設定、シード、入力順を揃える。
5. 初回とウォームアップ後を分け、同じ条件を複数回測る。回答の正誤・制約遵守・途中終了、初回応答時間、
   生成速度、[KV キャッシュ再利用](kv-cache-and-swa-tuning-20261221.md)、VRAM 使用量を比較する。
   中央値とばらつきを記録し、品質低下や通常の変動を超える性能差があれば、該当する変更を切り分けて再測定する。
6. 差分、比較結果、未検証項目をレビューに提示する。実モデルを測れなかった場合は性能判定を保留する。

## 第1段階のローカル検証記録

比較元は `331876a`。作業ブランチ `refactor/worker-generation` で
`worker/context.py` と `worker/metrics.py` を抽出し、生成設定と再試行処理を整理した。
画像取得後にリース残時間を再計算し、推論応答の途中切断をジョブの失敗として処理する変更を含む。

| 項目 | 変更前 | 変更後 |
|---|---:|---:|
| 単体テスト成功 | 123 | 127 |
| 失敗 / 管理者権限が必要なためスキップ | 0 / 2 | 0 / 2 |
| 通常完了 / 再試行後に完了 / 入力上限で拒否 | 71 / 71 / 18 | 71 / 71 / 18 |
| 160 ケース全体の CPU 時間中央値（11 回） | 132.50 ms | 130.72 ms |

[履歴の試験](../scripts/benchmark_worker_history.py)の 8 題に履歴件数 3 通りとコンテキスト長 3 通りを適用し、
[追加質問](../scripts/benchmark_followup_cache.py)の 4 件、モード別の 3 件、画像付き 1 件を加えた。
各入力で通常応答と初回上限到達を模擬し、160 ケースの結果と、再試行を含む送信本文 213 件が一致した。

この時間は固定応答を使ったローカル処理の計測値。実モデルの回答品質、推論速度、キャッシュ再利用、VRAM 使用量は未検証。

## 第2段階のローカル検証記録

比較元は `ec129a3`。投稿・画像・会話履歴を含む解説入力と、リース情報を持つワーカージョブを
[解説用の型定義](../local_llm_bots/model/explanation.py)にまとめた。
追加質問では投稿全体がプロンプトに入るため、入力は `TypedDict` で定義し、受信した辞書をそのまま使う。
実行時の検証は引き続き `validate_job()` が担う。生成設定は変更不可のデータクラスとして維持した。

画像のみの投稿で本文の欠落・null・空文字と追加項目を保持すること、投稿 ID のない手動入力を扱えることをテストに追加した。
単体テストは 129 件成功、管理者権限が必要な 2 件はスキップ。
第1段階と同じ 160 ケースの結果と送信本文 213 件は、比較元および `331876a` と一致した。
11 回の CPU 時間中央値は変更前 131.59 ms、変更後 130.83 ms。実モデルの性能判定は保留中。

## 第3段階のローカル検証記録

比較元は `a42b1d8`。旧形式、v2 解説、v2 追加質問について、項目の欠落、型違い、空値などを含む
430 ケースを比較した。受理した 56 件は元の辞書を維持し、拒否した 374 件は例外の型とメッセージが一致した。
既存のインポート経路と日時変換のテストを追加し、132 件成功、管理者権限が必要な 2 件はスキップ。

固定応答の 160 ケースと送信本文 213 件は比較元および `331876a` と一致した。
11 回の CPU 時間中央値は変更前 130.97 ms、変更後 130.50 ms。
稼働中の API への接続と実モデルの推論性能は未検証。

## 第4段階のローカル検証記録

比較元は `8951b16`。旧形式と v2 の入力、画像のみの投稿、コード、空白や改行を含む 121 入力を
自動・解説指定・評価指定の 3 通りで比較した。363 ケースすべてでモード、思考の要否、メッセージが一致した。
内訳は解説 121 件、評価 85 件、追加質問 155 件、一般的な話題 2 件。

固定応答の 160 ケースと送信本文 213 件は比較元および `331876a` と一致した。
11 回の CPU 時間中央値は変更前 130.91 ms、変更後 131.14 ms。
単体テストは 135 件成功、管理者権限が必要な 2 件はスキップ。実モデルの回答品質と性能は未検証。

## 第5段階のローカル検証記録

比較元は `fd873e0`。固定応答で通常生成 114 件、ストリーミング生成 342 件、アシスタントのイベント生成 171 件を比較した。
627 件すべてで送信本文、タイムアウト設定、返却値または例外、接続の解放状態が一致した。
時刻を固定したイベント生成の比較であり、実際の配信遅延は測定していない。

固定応答の解説 160 ケースと送信本文 213 件は比較元および `331876a` と一致した。
11 回の CPU 時間中央値は変更前 131.81 ms、変更後 131.15 ms。
単体テストは 137 件成功、管理者権限が必要な 2 件はスキップ。実モデルの回答品質と性能は未検証。
