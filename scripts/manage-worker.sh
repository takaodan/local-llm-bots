#!/usr/bin/env bash
set -euo pipefail

environment=${1:-}
action=${2:-}
if [[ $# != 2 || ! $environment =~ ^(dev|prod)$ || ! $action =~ ^(start|stop|restart|status|logs|enable|disable)$ ]]; then
  echo "使用方法: $0 dev|prod start|stop|restart|status|logs|enable|disable" >&2
  exit 2
fi
if [[ $environment == dev && $action == enable ]]; then
  echo "開発ワーカーは手動起動で運用してください" >&2
  exit 2
fi
service=chabot-ai-worker-$environment.service
if [[ $environment == prod ]]; then
  # 本番操作の権限取得を呼び出し元で明示
  if [[ $EUID != 0 ]]; then
    echo "本番の操作はsudoを付けて実行してください" >&2
    exit 1
  fi
  manager=(systemctl)
  journal=(journalctl)
else
  # rootのユーザーサービスを誤操作しないよう拒否
  if [[ $EUID == 0 ]]; then
    echo "開発の操作はsudoを付けず通常ユーザーで実行してください" >&2
    exit 1
  fi
  manager=(systemctl --user)
  journal=(journalctl --user)
  if [[ $action == start || $action == restart ]]; then
    echo "注意: OllamaとGPUは本番と共有。推論の同時実行は本番の遅延要因になります。" >&2
  fi
fi
if [[ $action == logs ]]; then
  "${journal[@]}" -u "$service" -n 50 --no-pager
else
  "${manager[@]}" "$action" "$service"
fi
