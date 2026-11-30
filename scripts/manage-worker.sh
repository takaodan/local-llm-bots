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
  manager=(sudo systemctl)
  journal=(sudo journalctl)
else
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
