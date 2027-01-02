# 依存関係更新と脆弱性監査の運用

## 1. 目的と対象範囲

本リポジトリは Python 標準ライブラリのみで動作し、外部 Python パッケージや依存マニフェストを持たない構成を維持しています。一方で、CI で利用する GitHub Actions には継続的なバージョン更新と脆弱性監視が必要です。

本書では、Dependabot と依存監査ワークフローの役割分担、ハードニング方針、導入・確認手順、および将来外部 Python 依存を追加する際の切り替えルールを整理します。

### 既存ワークフローとの役割分担

| 仕組み | ファイル | 対象・役割 | 実行タイミング |
| --- | --- | --- | --- |
| セキュリティ検査 | `.github/workflows/security.yml` | Gitleaks による Git 履歴の秘密情報検査、Trivy による脆弱性・設定ミス検査（`HIGH`/`CRITICAL`） | push / PR / 手動 |
| 依存更新 PR | `.github/dependabot.yml` | GitHub Actions の通常更新（週次・7 日待機）およびセキュリティ更新（即時） | 週次（月曜） / アラート発生時 |
| 依存監査・PR レビュー | `.github/workflows/dependency-security.yml` | Python 外部依存・マニフェスト未導入状態の静的監査（`python-dependencies`）、PR 差分の依存関係レビュー（`dependency-review`） | PR（`main` 向け） / 週次（月曜 00:00 UTC） / 手動 |

> 既存の `.github/workflows/security.yml` は変更せず維持し、依存監査は独立したワークフローとして追加しています。

---

## 2. 制限事項

- **対象外のレイヤー**: Python 本体、OS パッケージ、GPU ドライバ、Ollama 本体やモデルファイル等の外部ツールは、本ワークフローの監査対象外です（サーバー側の構築・保守は [運用手順](operations.md) / [ML サーバー構築手順](server-setup.md) で管理します）。
- **週次・手動実行における Actions 脆弱性スキャン**: `dependency-review` ジョブは `pull_request` イベント時のみ動作し、PR で変更された依存差分を検査します。週次・手動実行では既存ワークフロー内の全 Actions に対する脆弱性スキャンは行わず、GitHub の **Dependabot alerts** および **Dependabot security updates** で補完します。
- **静的 `import` 解析の範囲と限界**: `scripts/audit_dependencies.py` は除外ディレクトリ（`.git`・`.venv`・`__pycache__` 等）を除くリポジトリ全体の `*.py` の静的 `import` と、ルート直下の依存マニフェスト（`requirements*.txt` / `requirements*.in` / `pyproject.toml` / `poetry.lock` / `uv.lock` / `Pipfile*` / `setup.py` / `setup.cfg`）を検査します。また、`python-dependencies` ジョブでは監査スクリプト自体のユニットテスト（`tests/test_dependency_audit.py`）も併せて実行します。動的インポート（`importlib.import_module` 等）やサブディレクトリ配下のマニフェストは自動検出の対象外となるため、レビュー時に確認します。

---

## 3. ハードニング方針

- **GitHub Actions のフル SHA 固定**: すべての `uses:` は公式リリースのフルコミット SHA とバージョンコメント（例: `# v6.0.0`）で固定し、タグ差し替えによるサプライチェーン攻撃を防ぎます。
- **最小権限と認証情報の非永続化**: ワークフロー権限は `permissions: contents: read` に制限し、すべての `actions/checkout` に `persist-credentials: false` を指定します。
- **通常更新の 7 日間 cooldown**: `.github/dependabot.yml` の通常更新に `cooldown: { default-days: 7 }` を設定し、公開直後の不具合や乗っ取りパッケージの即時取り込みを避けます（セキュリティ更新には適用されません）。
- **更新種別によるグループ分離**:
  - `actions-versions`: `minor` / `patch` の通常更新をまとめて確認負荷を抑えます。
  - `major` 更新: 破壊的変更やランタイム要件を確認するため、グループ化せず個別 PR とします。
  - `actions-security`: セキュリティ更新は `cooldown` や `update-types` の制限を設けず優先対応します。
- **自動マージなし**: Dependabot PR の自動マージは導入せず、CI 結果と差分を人手で確認してからマージします。
- **キャンセル時の Artifact 保存スキップ**: `actions/upload-artifact` には `if: ${{ !cancelled() }}` を指定し、監査失敗時（終了コード `1`）は証跡 JSON（`dependency-audit.json`）を保存しつつ、ワークフローキャンセル時は不要な保存をスキップします。

---

## 4. GitHub 側の設定確認と導入確認手順

### GitHub リポジトリ設定の確認

リポジトリの **Settings > Code security**（または **Security & analysis**）で以下が有効であることを確認します。

- **Dependency graph**: 有効（`dependency-review-action` および Dependabot の前提）
- **Dependabot alerts**: 有効
- **Dependabot security updates**: 有効
- **Actions の実行許可**: リポジトリの **Settings > Actions > General** で GitHub Actions の実行が許可されていること

### 導入確認手順

1. **手動実行（`workflow_dispatch`）**: GitHub の Actions タブから `Dependency security` を手動実行し、`python-dependencies` が成功して `dependency-audit-<run_id>-<run_attempt>` Artifact および Step Summary に `not_applicable` が出力されることを確認します。
2. **Dependabot の稼働確認**: **Insights > Dependency graph > Dependabot** のログで `.github/dependabot.yml` の読み込みエラーがないこと、および更新対象がある場合に PR が作成されることを確認します。
3. **PR でのテスト確認**: PR 作成・更新時に `python-dependencies` と `dependency-review` の両ジョブが起動し、成功することを確認します。
4. **週次起動の確認**: 翌月曜（`0 0 * * 1` UTC）の定期実行で `python-dependencies` が正常終了することを確認します。
5. **必須チェック化**: 数回の実行で安定動作を確認した後、`main` ブランチのブランチ保護ルール（または Ruleset）で `python-dependencies` / `dependency-review` を必須ステータスチェックへ追加することを検討します。

---

## 5. 外部 Python 依存を追加する際の切り替え手順と例外ルール

### 監査方式の切り替え手順

外部 Python パッケージ（`requirements.txt` や `pyproject.toml`、`uv.lock` 等）を正式導入すると、`scripts/audit_dependencies.py` は `python_audit: "configuration_required"` を出力して終了コード `1` で失敗します。導入時は同じ PR 内で以下の切り替えを行います。

1. **依存のロック固定**: ハッシュまたはロックファイル（`uv.lock`、`poetry.lock`、ハッシュ付き `requirements.txt` 等）でバージョンを固定する。
2. **Dependabot 対象追加**: `.github/dependabot.yml` に `package-ecosystem: pip`（または使用ツールに応じたエコシステム）を追加する（通常更新 7 日 cooldown・セキュリティ更新優先の方針を踏襲）。
3. **脆弱性スキャンの組み込み**: `.github/workflows/dependency-security.yml` の `python-dependencies` ジョブを `pip-audit` 等による実依存スキャンへ切り替え、監査結果 JSON を Artifact として保存する。
4. **テストと文書の更新**: `tests/test_dependency_audit.py` と本書の対象範囲・制限事項を新しい運用に合わせて更新する。

### 例外記録ルール

やむを得ず特定の脆弱性アラートや更新を一時保留する場合は、以下の項目を PR 説明または本書の末尾に記録し、無期限放置を避けます。

- 対象のパッケージ／Action 名と該当 CVE・GHSA ID
- 一時保留する理由と本リポジトリへの実影響の評価
- 代替策（緩和策）の有無
- 再評価・解消の期限（原則 30 日以内）
