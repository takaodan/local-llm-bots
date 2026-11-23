import contextlib
import io
import unittest
from unittest.mock import patch

from local_llm_bots.cli.explain import main


class ExplainCliTests(unittest.TestCase):
    @patch("local_llm_bots.cli.explain.generate_explanation", return_value={"body": "投稿の説明"})
    def test_passes_post_and_parent_to_worker_generator(self, generate):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["--parent", "親の本文", "対象の本文"]), 0)
        job = generate.call_args.args[0]
        self.assertEqual(job["parentPost"]["body"], "親の本文")
        self.assertEqual(job["targetPost"]["body"], "対象の本文")
        self.assertEqual(output.getvalue(), "投稿の説明\n")


if __name__ == "__main__":
    unittest.main()
