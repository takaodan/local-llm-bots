import io
import json
import unittest
from unittest.mock import patch

from local_llm_bots.model.ollama import generate


class GenerationTests(unittest.TestCase):
    def test_invalid_responses(self):
        for result in ([], {}, {"message": {"content": ""}, "done": True},
                       {"message": {"content": "返答"}, "done": False}):
            with self.subTest(result=result):
                response = io.BytesIO(json.dumps(result).encode())
                with patch("local_llm_bots.model.ollama.urllib.request.urlopen", return_value=response):
                    with self.assertRaises(ValueError):
                        generate([{"role": "user", "content": "質問"}])


if __name__ == "__main__":
    unittest.main()
