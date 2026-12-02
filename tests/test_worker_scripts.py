import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class WorkerScriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.bin = self.home / 'bin'
        self.bin.mkdir()
        self.calls = self.home / 'calls'
        for name in ('systemctl', 'journalctl', 'sudo'):
            command = self.bin / name
            command.write_text('#!/bin/sh\nprintf "%s\\n" "$0 $*" >> "$CALLS"\n')
            command.chmod(0o755)
        curl = self.bin / 'curl'
        curl.write_text('''#!/bin/sh
printf '%s\\n' "$*" >> "$CALLS"
case "$*" in
  *api/tags*) printf '{"models":[{"name":"test-model:latest"}]}' ;;
esac
''')
        curl.chmod(0o755)
        self.env = dict(os.environ, HOME=str(self.home), CALLS=str(self.calls),
                        PATH=str(self.bin) + os.pathsep + os.environ['PATH'])

    def run_script(self, script, *args):
        return subprocess.run(['bash', str(ROOT / 'scripts' / script), *args],
                              env=self.env, capture_output=True, text=True)

    def test_environment_is_required_before_any_operation(self):
        for script in ('install-worker-service.sh', 'check-worker.sh',
                       'manage-worker.sh', 'deploy-worker-prod.sh'):
            result = self.run_script(script)
            self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(self.calls.exists())

    @unittest.skipIf(os.geteuid() == 0, "開発は通常ユーザーで検証")
    def test_development_routes_to_user_service_manager(self):
        self.assertEqual(self.run_script('manage-worker.sh', 'dev', 'status').returncode, 0)
        calls = self.calls.read_text()
        self.assertIn('systemctl --user status chabot-ai-worker-dev.service', calls)
        self.assertNotIn('sudo', calls)

    @unittest.skipIf(os.geteuid() == 0, "開発は通常ユーザーで検証")
    def test_development_cannot_be_enabled_and_warns_on_start(self):
        result = self.run_script('manage-worker.sh', 'dev', 'enable')
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.calls.exists())
        result = self.run_script('manage-worker.sh', 'dev', 'start')
        self.assertEqual(result.returncode, 0)
        self.assertIn('GPU', result.stderr)

    @unittest.skipIf(os.geteuid() == 0, "開発は通常ユーザーで検証")
    def test_development_check_reads_only_development_settings(self):
        config = self.home / '.config' / 'local-llm-bots'
        config.mkdir(parents=True)
        (config / 'dev.env').write_text(
            'CHABOT_API_URL=http://127.0.0.1:13000\n'
            'OLLAMA_URL=http://127.0.0.1:11434\nOLLAMA_MODEL=test-model\n'
        )
        (config / 'chabot.env').write_text('CHABOT_API_URL=http://wrong.example\n')
        result = self.run_script('check-worker.sh', 'dev')
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls.read_text()
        self.assertIn('127.0.0.1:13000/api/health', calls)
        self.assertIn('127.0.0.1:11434/api/tags', calls)
        self.assertNotIn('wrong.example', calls)

    def test_invalid_environment_and_action_never_reach_systemctl(self):
        for args in [('test', 'start'), ('prod', 'delete'), ('dev', 'start', 'extra')]:
            self.assertEqual(self.run_script('manage-worker.sh', *args).returncode, 2)
        self.assertFalse(self.calls.exists())

    @unittest.skipIf(os.geteuid() == 0, "通常ユーザーの権限拒否を検証")
    def test_unprivileged_production_operations_are_rejected(self):
        for action in ('start', 'stop', 'restart', 'status', 'logs', 'enable', 'disable'):
            result = self.run_script('manage-worker.sh', 'prod', action)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn('sudo', result.stderr)
        self.assertEqual(self.run_script('check-worker.sh', 'prod').returncode, 1)
        self.assertFalse(self.calls.exists())

    @unittest.skipUnless(os.geteuid() == 0, "root実行時のみ検証")
    def test_root_production_uses_no_nested_sudo(self):
        for action in ('status', 'logs'):
            self.assertEqual(self.run_script('manage-worker.sh', 'prod', action).returncode, 0)
        calls = self.calls.read_text()
        self.assertIn('systemctl status chabot-ai-worker-prod.service', calls)
        self.assertIn('journalctl -u chabot-ai-worker-prod.service', calls)
        self.assertNotIn('/sudo', calls)

    @unittest.skipUnless(os.geteuid() == 0, "root実行時のみ検証")
    def test_root_development_is_rejected(self):
        for script, args in [('manage-worker.sh', ('dev', 'start')),
                             ('check-worker.sh', ('dev',))]:
            result = self.run_script(script, *args)
            self.assertEqual(result.returncode, 1)
            self.assertIn('通常ユーザー', result.stderr)
        self.assertFalse(self.calls.exists())
