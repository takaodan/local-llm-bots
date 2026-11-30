#!/usr/bin/env bash
set -euo pipefail

environment=${1:-}
if [[ $# != 1 || ! $environment =~ ^(dev|prod)$ ]]; then
  echo "使用方法: $0 dev|prod" >&2
  exit 2
fi
repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
if [[ $environment == prod ]]; then
  if [[ $EUID != 0 ]]; then
    echo "本番の導入は管理者権限で実行してください" >&2
    exit 1
  fi
  if ! id chabot-ai-worker >/dev/null 2>&1; then
    useradd --system --user-group --no-create-home --shell /usr/sbin/nologin chabot-ai-worker
  fi
  install -d -o root -g root -m 755 /opt/chabot-ai-worker-prod /opt/chabot-ai-worker-prod/releases
  install -d -o root -g root -m 700 /etc/local-llm-bots
  if [[ ! -e /etc/local-llm-bots/prod.env ]]; then
    install -o root -g root -m 600 "$repo_dir/deploy/worker-prod.env.example" /etc/local-llm-bots/prod.env
  fi
  chown root:root /etc/local-llm-bots/prod.env
  chmod 600 /etc/local-llm-bots/prod.env
  install -o root -g root -m 644 "$repo_dir/deploy/systemd/chabot-ai-worker-prod.service" /etc/systemd/system/
  systemctl daemon-reload
  echo "本番サービスを配置しました。設定・コード配置後に明示的に起動してください。"
  exit 0
fi
if [[ $EUID == 0 ]]; then
  echo "開発の導入は通常ユーザーで実行してください" >&2
  exit 1
fi
# systemdのパス展開による誤動作を防ぐため、特殊文字を含む配置先は拒否
if [[ ! $repo_dir =~ ^/[a-zA-Z0-9_./-]+$ ]]; then
  echo "配置先には英数字・ハイフン・アンダースコア・ドットのみ使用してください" >&2
  exit 1
fi
config_dir=$HOME/.config/local-llm-bots
unit_dir=$HOME/.config/systemd/user
mkdir -p "$config_dir" "$unit_dir"
if [[ ! -e $config_dir/dev.env ]]; then
  install -m 600 "$repo_dir/deploy/worker-dev.env.example" "$config_dir/dev.env"
fi
sed "s|@REPO_DIR@|$repo_dir|g" "$repo_dir/deploy/systemd/chabot-ai-worker-dev.service.in" > "$unit_dir/chabot-ai-worker-dev.service"
chmod 644 "$unit_dir/chabot-ai-worker-dev.service"
systemctl --user daemon-reload
# 導入だけでキューを取得しないよう、自動起動・再起動は行わない
echo "開発サービスを配置しました。dev.env設定後にmanage-worker.sh dev startで起動してください。"
