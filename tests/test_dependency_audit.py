"""scripts/audit_dependencies.py のユニットテスト。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import audit_dependencies


class DependencyAuditTest(unittest.TestCase):
    def _write_file(self, path: Path, content: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_stdlib_and_local_imports_return_not_applicable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_file(root / "root_helper.py", "import json\n")
            self._write_file(
                root / "local_llm_bots" / "app.py",
                "import sys\nfrom pathlib import Path\nimport root_helper\nfrom . import sub\n",
            )
            self._write_file(root / "local_llm_bots" / "sub.py", "import os\n")
            self._write_file(
                root / "scripts" / "tool.py",
                "import helper_sibling\nfrom local_llm_bots import app\n",
            )
            self._write_file(root / "scripts" / "helper_sibling.py", "import re\n")
            self._write_file(
                root / "tests" / "test_app.py",
                "import unittest\nfrom scripts import tool\n",
            )

            report = audit_dependencies.audit_repository(root)

            self.assertEqual(report["python_audit"], "not_applicable")
            self.assertEqual(report["manifests"], [])
            self.assertEqual(report["external_imports"], [])
            self.assertEqual(report["scanned_python_files"], 6)

    def test_conditional_external_import_returns_configuration_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_file(
                root / "local_llm_bots" / "client.py",
                "try:\n    import requests\nexcept ImportError:\n    requests = None\n",
            )

            report = audit_dependencies.audit_repository(root)

            self.assertEqual(report["python_audit"], "configuration_required")
            self.assertEqual(report["manifests"], [])
            self.assertEqual(
                report["external_imports"],
                [
                    {
                        "file": "local_llm_bots/client.py",
                        "line": 2,
                        "module": "requests",
                    }
                ],
            )

    def test_non_package_directory_does_not_mask_external_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_file(root / "app.py", "import requests\n")
            self._write_file(root / "requests" / "data.json", "{}\n")

            report = audit_dependencies.audit_repository(root)

            self.assertEqual(report["python_audit"], "configuration_required")
            self.assertEqual(
                report["external_imports"],
                [
                    {
                        "file": "app.py",
                        "line": 1,
                        "module": "requests",
                    }
                ],
            )

    def test_new_directory_python_files_are_scanned_and_excluded_dirs_skipped(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_file(root / "tools" / "app.py", "import requests\n")
            self._write_file(
                root / ".venv" / "lib" / "third_party.py", "import httpx\n"
            )

            report = audit_dependencies.audit_repository(root)

            self.assertEqual(report["python_audit"], "configuration_required")
            self.assertEqual(report["scanned_python_files"], 1)
            self.assertEqual(
                report["external_imports"],
                [
                    {
                        "file": "tools/app.py",
                        "line": 1,
                        "module": "requests",
                    }
                ],
            )

    def test_manifests_return_configuration_required(self) -> None:
        manifest_names = [
            "requirements.txt",
            "requirements-dev.txt",
            "requirements.in",
            "requirements-dev.in",
            "pyproject.toml",
            "uv.lock",
            "poetry.lock",
            "Pipfile",
            "setup.py",
            "setup.cfg",
        ]
        for manifest_name in manifest_names:
            with self.subTest(manifest=manifest_name):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    self._write_file(root / "local_llm_bots" / "app.py", "import json\n")
                    self._write_file(root / manifest_name, "# placeholder\n")

                    report = audit_dependencies.audit_repository(root)

                    self.assertEqual(report["python_audit"], "configuration_required")
                    self.assertEqual(report["manifests"], [manifest_name])

    def test_main_writes_report_and_step_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo_root = tmp_path / "repo"
            out_dir = tmp_path / "out"
            out_dir.mkdir()
            summary_file = tmp_path / "summary.md"
            self._write_file(repo_root / "local_llm_bots" / "app.py", "import json\n")

            output_json = out_dir / "dependency-audit.json"
            with mock.patch.dict(
                os.environ, {"GITHUB_STEP_SUMMARY": str(summary_file)}
            ):
                exit_code = audit_dependencies.main(
                    ["--root", str(repo_root), "--output", str(output_json)]
                )

            self.assertEqual(exit_code, 0)
            saved = json.loads(output_json.read_text(encoding="utf-8"))
            self.assertEqual(saved["python_audit"], "not_applicable")
            summary_text = summary_file.read_text(encoding="utf-8")
            self.assertIn("not_applicable", summary_text)


if __name__ == "__main__":
    unittest.main()
