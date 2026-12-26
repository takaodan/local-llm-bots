"""生成前に指定セッションの題材と非公開保存先だけを確認。"""

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

if __package__:
    from .check_similarity import grams
    from .validate_cases import CATEGORIES, require
else:
    from check_similarity import grams
    from validate_cases import CATEGORIES, require


def check_access(root, session):
    root = root.resolve(strict=True)
    repo = Path(__file__).resolve().parents[1]
    require(not root.is_relative_to(repo), "非公開保存先はリポジトリ外に指定")
    require(grams({"targetPost": {"body": "abc"}, "history": []}) == {"abc"}, "n-gram")
    splits = {"A": {"holdout": 25}, "B": {"dev": 15, "train": 120}}
    for split, size in splits[session].items():
        path = root / "topics" / f"{split}.json"
        require(path.resolve().is_relative_to(root), "題材の参照先を確認")
        topics = json.loads(path.read_text(encoding="utf-8"))
        require(set(topics) == set(CATEGORIES), split)
        for values in topics.values():
            require(isinstance(values, list) and len(values) == len(set(values)) == size, split)
    with NamedTemporaryFile(dir=root) as probe:
        probe.write(b"ok")
        probe.flush()
    print(f"セッション{session} 検証コード、題材、保存先の書き込みを確認済み")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", choices=["A", "B"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    check_access(args.directory, args.session)
