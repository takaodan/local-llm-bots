#!/usr/bin/env bash
set -euo pipefail

config_dir=$HOME/.config
env_file=$config_dir/local-llm-bots/chabot.env
service_name=chabot-ai-worker.service

if [[ ! -r $env_file ]]; then
  echo "環境設定が読めません: $env_file" >&2
  exit 1
fi

if ! systemctl --user is-active --quiet "$service_name"; then
  echo "$service_name は停止しています" >&2
  exit 1
fi

# 環境ファイルから疎通確認に必要なURLだけを抽出
api_url=$(sed -n 's/^CHABOT_API_URL=//p' "$env_file" | tail -n 1)
ollama_url=$(sed -n 's/^OLLAMA_URL=//p' "$env_file" | tail -n 1)
ollama_url=${ollama_url:-http://127.0.0.1:11434}
model=$(sed -n 's/^OLLAMA_MODEL=//p' "$env_file" | tail -n 1)
model=${model:-gemma3:4b}

if [[ -z $api_url ]]; then
  echo "CHABOT_API_URL が未設定です" >&2
  exit 1
fi

# サービス稼働とAPI疎通を区別するため、失敗した接続先を表示
if ! curl --fail --silent --show-error --max-time 5 \
  "${api_url%/}/api/health" >/dev/null; then
  echo "ジョブAPIのヘルスチェックに失敗しました" >&2
  exit 1
fi

if ! models=$(curl --fail --silent --show-error --max-time 5 \
  "${ollama_url%/}/api/tags"); then
  echo "Ollamaへの接続に失敗しました" >&2
  exit 1
fi
echo "$service_name は稼働中です。Chabot API と Ollama に接続できました。"

# ダウンロード済みモデルを確認。メモリへのロードは不要
printf '%s' "$models" | python3 -c '
import json
import sys

requested = sys.argv[1]
if ":" not in requested.rsplit("/", 1)[-1]:
    requested += ":latest"
available = {model["name"] for model in json.load(sys.stdin)["models"]}
if requested not in available:
    print(f"指定モデルが未導入です: {requested}", file=sys.stderr)
    sys.exit(1)
' "$model"
echo "指定モデル $model は導入済みです。"
