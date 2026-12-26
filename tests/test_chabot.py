from datetime import datetime, timezone
import unittest

from local_llm_bots.integrations.chabot import api, validation
from local_llm_bots.worker import api as legacy


class ChabotTests(unittest.TestCase):
    def test_worker_imports_share_the_same_implementation(self):
        self.assertIs(legacy.WorkerApi, api.WorkerApi)
        self.assertIs(legacy.ApiError, api.ApiError)
        self.assertIs(legacy.validate_job, validation.validate_job)

    def test_lease_expiry_preserves_instant_across_offsets(self):
        expected = datetime(2030, 1, 1, tzinfo=timezone.utc)
        for timestamp in ("2030-01-01T00:00:00Z", "2030-01-01T09:00:00+09:00"):
            with self.subTest(timestamp=timestamp):
                self.assertEqual(validation.parse_lease_expiry(timestamp), expected)

    def test_invalid_lease_expiry_reports_reason(self):
        for timestamp, reason in (
            ("invalid", "リース期限が不正です"),
            ("2030-01-01T00:00:00", "リース期限にタイムゾーンがありません"),
        ):
            with self.subTest(timestamp=timestamp), self.assertRaisesRegex(ValueError, reason):
                validation.parse_lease_expiry(timestamp)
