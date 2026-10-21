import unittest

from pr_reviewer.ui.store import UiStore


class UiStoreTest(unittest.TestCase):
    def setUp(self):
        self.store = UiStore(":memory:")
        self.review_id = self.store.create_review("org/repo", 1, "u", "sonnet", "medium", 2.0)

    def test_active_review_blocks_until_finished(self):
        self.assertTrue(self.store.has_active_review())
        self.store.update_review(self.review_id, status="done")
        self.assertFalse(self.store.has_active_review())

    def test_update_rejects_unknown_columns(self):
        with self.assertRaises(ValueError):
            self.store.update_review(self.review_id, **{"status = 'x', repo": "y"})
        with self.assertRaises(ValueError):
            self.store.update_finding(1, review_id=2)

    def test_publish_claim_only_from_approved_once(self):
        self.store.add_findings(self.review_id, [{"kind": "general", "body": "x"}])
        finding_id = self.store.list_findings(self.review_id)[0]["id"]
        self.assertFalse(self.store.claim_for_publish(finding_id))
        self.store.update_finding(finding_id, status="approved")
        self.assertTrue(self.store.claim_for_publish(finding_id))
        self.assertFalse(self.store.claim_for_publish(finding_id))

    def test_restart_fails_running_reviews_and_releases_publishing(self):
        self.store.add_findings(self.review_id, [{"kind": "general", "body": "x"}])
        finding_id = self.store.list_findings(self.review_id)[0]["id"]
        self.store.update_finding(finding_id, status="approved")
        self.store.claim_for_publish(finding_id)
        self.assertEqual(self.store.fail_interrupted(), 1)
        self.assertEqual(self.store.get_review(self.review_id)["status"], "error")
        self.assertEqual(self.store.get_finding(finding_id)["status"], "approved")

    def test_list_counts_findings_and_posted(self):
        self.store.add_findings(self.review_id, [{"kind": "general", "body": "a"},
                                                 {"kind": "general", "body": "b"}])
        first = self.store.list_findings(self.review_id)[0]["id"]
        self.store.update_finding(first, status="posted")
        summary = self.store.list_reviews()[0]
        self.assertEqual((summary["findings"], summary["posted"]), (2, 1))


if __name__ == "__main__":
    unittest.main()
