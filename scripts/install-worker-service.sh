#!/usr/bin/env bash
set -euo pipefail

# テンプレートのWorkingDirectoryと配置先を一致
repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
service_name=chabot-ai-worker.service
config_dir=$HOME/.config
env_dir=$config_dir/local-llm-bots
systemd_dir=$config_dir/systemd/user
env_file=$env_dir/chabot.env
service_file=$systemd_dir/$service_name

if [[ $repo_dir != "$HOME/projects/local-llm-bots" ]]; then
  echo "このサービステンプレートは $HOME/projects/local-llm-bots への配置を前提としています: $repo_dir" >&2
  exit 1
fi

mkdir -p -- "$env_dir" "$systemd_dir"
# 初回は秘密情報を含まないひな形を作成し、設定待ち
if [[ ! -e $env_file ]]; then
  install -m 600 -- "$repo_dir/deploy/worker.env.example" "$env_file"
  echo "環境設定を作成しました: $env_file"
  echo "WORKER_TOKEN を設定してから、このスクリプトを再実行してください。"
  exit 0
fi

if [[ ! -s $env_file ]] || ! grep -Eq '^WORKER_TOKEN=.{32,}$' "$env_file"; then
  echo "WORKER_TOKEN に32文字以上のトークンを設定してください: $env_file" >&2
  exit 1
fi
chmod 600 -- "$env_file"

# 更新したユニットを再読み込みし、環境変数も含めて再起動
install -m 644 -- "$repo_dir/deploy/systemd/$service_name" "$service_file"
systemctl --user daemon-reload
systemctl --user enable "$service_name"
systemctl --user restart "$service_name"
systemctl --user is-active "$service_name"
echo "ログアウト後も継続する場合: loginctl enable-linger $USER"
