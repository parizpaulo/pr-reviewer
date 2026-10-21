import unittest

from pr_reviewer.config import ConfigError
from pr_reviewer.selection import select_tier

from .helpers import make_config


class SelectTierTest(unittest.TestCase):
    def setUp(self):
        self.config = make_config()

    def tier(self, changes, repo="org/repo"):
        return select_tier(self.config, repo, changes).tier.name

    def test_small_change_uses_cheapest_tier(self):
        self.assertEqual(self.tier({"src/a.php": 20, "src/b.php": 10}), "small")

    def test_too_many_files_moves_up_even_with_few_lines(self):
        self.assertEqual(self.tier({f"src/{i}.php": 1 for i in range(4)}), "medium")

    def test_large_change_uses_last_tier(self):
        self.assertEqual(self.tier({"src/a.php": 301}), "large")

    def test_risky_path_forces_risk_tier(self):
        choice = select_tier(self.config, "org/repo", {"database/migrations/x.php": 5})
        self.assertEqual(choice.tier.name, "large")
        self.assertIn("arquivo de risco: database/migrations/x.php", choice.reasons)

    def test_pci_repo_has_minimum_tier(self):
        self.assertEqual(self.tier({"src/a.vue": 5}, repo="org/pci"), "medium")

    def test_pci_minimum_never_lowers_a_bigger_tier(self):
        self.assertEqual(self.tier({"src/a.vue": 400}, repo="org/pci"), "large")


class TierConfigTest(unittest.TestCase):
    def test_last_tier_must_be_unbounded(self):
        tiers = [{"name": "only", "model": "sonnet", "effort": "low", "max_budget_usd": 1.0,
                  "max_lines": 10}]
        with self.assertRaises(ConfigError):
            make_config(tiers=tiers)

    def test_selection_must_point_to_existing_tier(self):
        with self.assertRaises(ConfigError):
            make_config(selection={"risk_tier": "huge"})


if __name__ == "__main__":
    unittest.main()
