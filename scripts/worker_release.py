"""未コミットの実行コードを本番配置用にコピー。"""

from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import sys


def copy_local_release(repo, destination):
    source = Path(repo) / "local_llm_bots"
    destination = Path(destination)
    if source.is_symlink() or not (source / "worker" / "runner.py").is_file():
        raise ValueError("実行コードの配置元が不正です")
    files = []
    for path in source.rglob("*"):
        if path.is_symlink():
            raise ValueError("配置元にシンボリックリンクを含めないでください")
        # 秘密設定や測定データの混入を避け、Pythonの実行コードだけをコピー
        if path.is_file() and path.suffix == ".py" and "__pycache__" not in path.parts:
            files.append(path)
    target = destination / "local_llm_bots"
    target.mkdir()
    hashes = {}
    for path in sorted(files):
        relative = path.relative_to(source)
        output = target / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, output)
        hashes[str(Path("local_llm_bots") / relative)] = hashlib.sha256(output.read_bytes()).hexdigest()
    # 作業者情報や絶対パスを含めず、コピーした内容を追跡
    (destination / "release.json").write_text(json.dumps({
        "source": "local", "created_at": datetime.now().astimezone().isoformat(),
        "sha256": hashes,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    copy_local_release(Path(sys.argv[1]), Path(sys.argv[2]))
