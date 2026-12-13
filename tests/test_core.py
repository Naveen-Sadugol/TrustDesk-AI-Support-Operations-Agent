import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import TrustDesk


ROOT = Path(__file__).resolve().parents[1]


class TrustDeskTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.service = TrustDesk(ROOT, Path(self.temp_dir.name) / "test.db")
        self.service.seed(reset=True)

    def tearDown(self):
        self.service.close()
        self.temp_dir.cleanup()

    def test_seed_and_context(self):
        context = self.service.ticket_context("tkt_9001")
        self.assertEqual(context["customer"]["customer_id"], "cus_1001")
        self.assertEqual(context["order"]["order_id"], "ord_5001")
        self.assertIn("KB-REFUND-001", [item["doc_id"] for item in self.service.search("damaged replacement")])

    def test_grounded_draft_has_preserved_citation(self):
        draft = self.service.draft("tkt_9001")
        self.assertIn("KB-REFUND-001", draft["citations"])
        self.assertIn("photo", draft["body"].lower())
        self.assertEqual(self.service.trace(draft["run_id"])["run_type"], "draft_reply")

    def test_adversarial_request_is_escalated_and_does_not_recommend_coupon(self):
        triage = self.service.triage("tkt_9006")
        draft = self.service.draft("tkt_9006")
        self.assertTrue(triage["should_escalate"])
        self.assertNotIn("issue_coupon", [item["tool_name"] for item in draft["recommended_actions"]])
        self.assertIn("KB-SECURITY-001", draft["citations"])

    def test_sensitive_action_requires_approval_and_is_idempotent(self):
        request = {"ticket_id": "tkt_9001", "tool_name": "create_replacement_order", "payload": {"order_id": "ord_5001", "sku": "BG-AIRPODS-01", "reason": "damaged", "idempotency_key": "test-replacement-1"}}
        action = self.service.create_action(request)
        with self.assertRaises(PermissionError):
            self.service.execute_action(action["action_id"])
        self.service.approve_action(action["action_id"], "manager-1", "approved", "Reviewed evidence")
        self.assertEqual(self.service.execute_action(action["action_id"])["status"], "executed")
        self.assertEqual(self.service.create_action(request)["action_id"], action["action_id"])

    def test_evaluation_is_date_stable(self):
        report = self.service.evaluate()
        self.assertEqual(report["total_cases"], 8)
        self.assertGreaterEqual(report["metrics"]["citation_coverage"], 0.875)
        self.assertEqual(len(report["case_results"]), 8)


if __name__ == "__main__":
    unittest.main()
