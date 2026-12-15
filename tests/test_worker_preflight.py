import unittest

from local_llm_bots.worker.preflight import validate_environment


class WorkerPreflightTests(unittest.TestCase):
    def settings(self, port):
        return {
            "CHABOT_API_URL": f"http://127.0.0.1:{port}",
            "OLLAMA_URL": "http://127.0.0.1:11434",
            "WORKER_TOKEN": "test-only-" * 4,
        }

    def test_environments_accept_their_own_api(self):
        validate_environment("dev", self.settings(13000))
        validate_environment("prod", self.settings(3001))

    def test_dev_accepts_dedicated_ollama(self):
        values = self.settings(13000)
        values["OLLAMA_URL"] = "http://127.0.0.1:11435"
        validate_environment("dev", values)

    def test_swapped_api_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_environment("dev", self.settings(3001))
        with self.assertRaises(ValueError):
            validate_environment("prod", self.settings(13000))
        with self.assertRaises(ValueError):
            validate_environment("prod", self.settings(3000))

    def test_missing_token_and_nonshared_ollama_are_rejected(self):
        values = self.settings(3001)
        values["WORKER_TOKEN"] = ""
        with self.assertRaises(ValueError):
            validate_environment("prod", values)
        values = self.settings(3001)
        values["OLLAMA_URL"] = "http://127.0.0.1:11435"
        with self.assertRaises(ValueError):
            validate_environment("prod", values)
