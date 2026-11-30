#!/usr/bin/env bash
set -euo pipefail

# リモート取得は行わず、作業コードか手元のコミットを明示的に配置
if [[ $# != 3 || $1 != prod || ! ( $2 == --local || $2 =~ ^[0-9a-f]{40}$ ) ]]; then
  echo "使用方法: sudo $0 prod --local|<40桁のコミットID> <リポジトリ>" >&2
  exit 2
fi
if [[ $EUID != 0 ]]; then
  echo "本番の配置は管理者権限で実行してください" >&2
  exit 1
fi
source=$2
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if [[ $source == --local ]]; then
  release_id=local-$(date +%Y%m%dT%H%M%S%N%z)
else
  release_id=$source
fi
repo=$(realpath -- "$3")
base=/opt/chabot-ai-worker-prod
service=chabot-ai-worker-prod.service
if [[ ! -d $base/releases || ! -f /etc/systemd/system/$service ]]; then
  echo "先にinstall-worker-service.sh prodを実行してください" >&2
  exit 1
fi
exec 9>/run/lock/chabot-ai-worker-prod.lock
flock -n 9 || { echo "別の本番更新が実行中です" >&2; exit 1; }
if [[ $source != --local ]]; then
  git_cmd=(git -c "safe.directory=$repo" -C "$repo")
  "${git_cmd[@]}" cat-file -e "$source^{commit}"
  "${git_cmd[@]}" merge-base --is-ancestor "$source" refs/remotes/origin/main
fi

# 秘密設定はシェルとして実行せず、必要な設定と既存ワーカーの有無を検査
python3 - <<'PY'
from pathlib import Path
import subprocess
values = {}
for line in Path('/etc/local-llm-bots/prod.env').read_text().splitlines():
    if line.strip() and not line.lstrip().startswith('#'):
        key, _, value = line.partition('=')
        values[key] = value
if len(values.get('WORKER_TOKEN', '')) < 32:
    raise SystemExit('本番トークンを設定してください')
if values.get('CHABOT_API_URL') != 'http://127.0.0.1:3000':
    raise SystemExit('本番APIの接続先を確認してください')
if values.get('OLLAMA_URL') != 'http://127.0.0.1:11434':
    raise SystemExit('共有Ollamaの接続先を確認してください')
prod_pid = subprocess.check_output(
    ['systemctl', 'show', 'chabot-ai-worker-prod.service', '-p', 'MainPID', '--value'], text=True,
).strip()
for entry in Path('/proc').iterdir():
    if not entry.name.isdigit() or entry.name == prod_pid:
        continue
    try:
        args = (entry / 'cmdline').read_bytes().split(b'\0')
    except (FileNotFoundError, PermissionError, ProcessLookupError):
        continue
    if b'-m' in args and b'local_llm_bots.worker' in args:
        raise SystemExit('旧ワーカー・開発ワーカーを停止してから本番を配置してください')
PY
release=$base/releases/$release_id
if [[ ! -e $release ]]; then
  staging=$(mktemp -d "$base/releases/.staging-XXXXXXXX")
  trap 'rm -rf -- "$staging"' EXIT
  if [[ $source == --local ]]; then
    python3 "$script_dir/worker_release.py" "$repo" "$staging"
  else
  # 実行対象のコードだけを抽出し、シンボリックリンクなどは拒否
  "${git_cmd[@]}" archive "$source" local_llm_bots > "$staging/source.tar"
  python3 - "$staging" <<'PY'
from pathlib import Path
import sys
import tarfile
root = Path(sys.argv[1])
with tarfile.open(root / 'source.tar') as archive:
    members = archive.getmembers()
    for member in members:
        path = Path(member.name)
        if path.is_absolute() or '..' in path.parts or not (member.isfile() or member.isdir()):
            raise SystemExit('配置できないファイル形式です')
    archive.extractall(root, members=members, filter='data')
(root / 'source.tar').unlink()
PY
  fi
  chown -R root:root "$staging"
  find "$staging" -type d -exec chmod 755 {} +
  find "$staging" -type f -exec chmod 644 {} +
  mv -- "$staging" "$release"
  trap - EXIT
fi
# 既存配置を再利用する場合も、root以外が書き換え可能なコードを拒否
python3 - "$release" <<'PYCODE'
import os
from pathlib import Path
import sys
root = Path(sys.argv[1])
for path in [root, *root.rglob('*')]:
    info = path.lstat()
    if path.is_symlink() or info.st_uid != 0 or info.st_mode & 0o022:
        raise SystemExit('本番配置の所有者・権限が不正です')
PYCODE
previous=$(readlink "$base/current" || true)
# シンボリックリンクの置換をまとめ、配置途中のコード参照を防止
systemctl stop "$service"
ln -sfnT "releases/$release_id" "$base/.current-next"
mv -Tf "$base/.current-next" "$base/current"
# 起動直後の終了を見逃さないため、短い安定待ちを実施
if systemctl start "$service" && sleep 2 && systemctl is-active --quiet "$service"; then
  echo "配置完了: $release_id。疎通確認とWebからの解説依頼を実施してください。"
else
  systemctl stop "$service" || true
  if [[ -n $previous ]]; then
    ln -sfnT "$previous" "$base/.current-rollback"
    mv -Tf "$base/.current-rollback" "$base/current"
    systemctl start "$service"
  fi
  echo "本番起動に失敗。前の配置がある場合は復旧を試行済み" >&2
  exit 1
fi
