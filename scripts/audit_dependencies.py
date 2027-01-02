"""Python外部依存と依存マニフェストの有無を静的に監査するスクリプト。"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
from pathlib import Path
from typing import Any

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        "node_modules",
        "dist",
        "build",
    }
)
MANIFEST_PATTERNS = (
    "requirements*.txt",
    "requirements*.in",
    "pyproject.toml",
    "poetry.lock",
    "uv.lock",
    "Pipfile*",
    "setup.py",
    "setup.cfg",
)
DEFAULT_OUTPUT_NAME = "dependency-audit.json"


def _is_excluded_dir(name: str) -> bool:
    return name in EXCLUDED_DIRS or name.endswith(".egg-info")


def _stdlib_modules() -> frozenset[str]:
    # 標準ライブラリと組み込みモジュール名の一覧取得
    names = set(sys.builtin_module_names)
    if hasattr(sys, "stdlib_module_names"):
        names.update(sys.stdlib_module_names)
    names.add("__future__")
    return frozenset(names)


def collect_python_files(root: Path) -> list[Path]:
    """除外ディレクトリを除くリポジトリ全体のPythonファイルを収集。"""
    files: list[Path] = []
    for current, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not _is_excluded_dir(d))
        current_path = Path(current)
        for filename in sorted(filenames):
            if filename.endswith(".py"):
                file_path = current_path / filename
                if file_path.is_file():
                    files.append(file_path)
    return sorted(files, key=lambda p: p.relative_to(root).as_posix())


def collect_manifests(root: Path) -> list[str]:
    """ルート直下のPython依存マニフェストを収集。"""
    manifests: set[str] = set()
    for pattern in MANIFEST_PATTERNS:
        for path in root.glob(pattern):
            if path.is_file():
                manifests.add(path.relative_to(root).as_posix())
    return sorted(manifests)


def _has_python_files(directory: Path) -> bool:
    # 除外ディレクトリ配下を除きPythonファイルの実体が存在するか確認
    for _, dirnames, filenames in os.walk(directory):
        dirnames[:] = [d for d in dirnames if not _is_excluded_dir(d)]
        if any(name.endswith(".py") for name in filenames):
            return True
    return False


def _allowed_local_modules(root: Path) -> set[str]:
    # ルート直下の*.pyステムとPythonファイルを含む実在ディレクトリ名をローカル許可
    allowed: set[str] = set()
    for entry in root.iterdir():
        if entry.is_file() and entry.suffix == ".py":
            allowed.add(entry.stem)
        elif (
            entry.is_dir()
            and not _is_excluded_dir(entry.name)
            and _has_python_files(entry)
        ):
            allowed.add(entry.name)
    return allowed


def _sibling_modules(file_path: Path) -> set[str]:
    # 同ディレクトリ内の.pyステムと__init__.pyを持つパッケージのみローカル許可
    siblings: set[str] = set()
    parent = file_path.parent
    if not parent.is_dir():
        return siblings
    for entry in parent.iterdir():
        if entry.is_file() and entry.suffix == ".py":
            siblings.add(entry.stem)
        elif (
            entry.is_dir()
            and not _is_excluded_dir(entry.name)
            and (entry / "__init__.py").is_file()
        ):
            siblings.add(entry.name)
    return siblings


def find_external_imports(
    root: Path,
    python_files: list[Path],
    stdlib_names: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    """静的AST解析で標準ライブラリ・ローカル以外のimportを検出。"""
    stdlib = stdlib_names if stdlib_names is not None else _stdlib_modules()
    root_local = _allowed_local_modules(root)
    findings: list[dict[str, Any]] = []

    for file_path in python_files:
        source = file_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(file_path))
        allowed = stdlib | root_local | _sibling_modules(file_path)
        rel_path = file_path.relative_to(root).as_posix()
        seen_in_file: set[tuple[int, str]] = set()

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top_level = alias.name.split(".", 1)[0]
                    if top_level and top_level not in allowed:
                        key = (node.lineno, top_level)
                        if key not in seen_in_file:
                            seen_in_file.add(key)
                            findings.append(
                                {
                                    "file": rel_path,
                                    "line": node.lineno,
                                    "module": top_level,
                                }
                            )
            elif isinstance(node, ast.ImportFrom):
                # 相対importはローカル参照として除外
                if node.level > 0 or not node.module:
                    continue
                top_level = node.module.split(".", 1)[0]
                if top_level and top_level not in allowed:
                    key = (node.lineno, top_level)
                    if key not in seen_in_file:
                        seen_in_file.add(key)
                        findings.append(
                            {
                                "file": rel_path,
                                "line": node.lineno,
                                "module": top_level,
                            }
                        )

    findings.sort(key=lambda item: (item["file"], item["line"], item["module"]))
    return findings


def audit_repository(root: Path) -> dict[str, Any]:
    """リポジトリ全体のPython外部依存とマニフェストを監査。"""
    python_files = collect_python_files(root)
    manifests = collect_manifests(root)
    external_imports = find_external_imports(root, python_files)

    status = (
        "configuration_required"
        if manifests or external_imports
        else "not_applicable"
    )
    return {
        "python_audit": status,
        "scanned_python_files": len(python_files),
        "manifests": manifests,
        "external_imports": external_imports,
    }


def format_markdown_summary(report: dict[str, Any]) -> str:
    """GitHub Actions Step Summary向けのMarkdownサマリー生成。"""
    lines = [
        "## Python dependency audit",
        "",
        f"- Status: `{report['python_audit']}`",
        f"- Scanned Python files: `{report['scanned_python_files']}`",
        f"- Manifests found: `{len(report['manifests'])}`",
        f"- External imports found: `{len(report['external_imports'])}`",
    ]
    if report["manifests"]:
        lines.append("")
        lines.append("### Manifests")
        for manifest in report["manifests"]:
            lines.append(f"- `{manifest}`")
    if report["external_imports"]:
        lines.append("")
        lines.append("### External imports")
        for item in report["external_imports"]:
            lines.append(
                f"- `{item['file']}:{item['line']}` -> `{item['module']}`"
            )
    lines.append("")
    return "\n".join(lines)


def write_outputs(
    report: dict[str, Any],
    output_path: Path,
    summary_path: str | None = None,
) -> None:
    """監査結果JSONの保存および標準出力・Step Summaryへの出力。"""
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"python_audit={report['python_audit']} "
        f"scanned_python_files={report['scanned_python_files']} "
        f"manifests={len(report['manifests'])} "
        f"external_imports={len(report['external_imports'])}"
    )
    if report["manifests"]:
        print("manifests:", ", ".join(report["manifests"]))
    if report["external_imports"]:
        for item in report["external_imports"]:
            print(
                f"external_import: {item['file']}:{item['line']} ({item['module']})"
            )

    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as handle:
            handle.write(format_markdown_summary(report))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    default_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Python外部依存と依存マニフェストの有無を静的に監査。"
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=default_root,
        help="監査対象のリポジトリルート",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(DEFAULT_OUTPUT_NAME),
        help="監査結果JSONの出力先（既定: カレントディレクトリのdependency-audit.json）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = audit_repository(args.root.resolve())
    write_outputs(
        report,
        output_path=args.output,
        summary_path=os.environ.get("GITHUB_STEP_SUMMARY"),
    )
    return 0 if report["python_audit"] == "not_applicable" else 1


if __name__ == "__main__":
    raise SystemExit(main())
