import unittest

from tests.helpers import make_config


class AutoApproveConfigTest(unittest.TestCase):
    def test_auto_approve_defaults_to_false(self):
        self.assertFalse(make_config().auto_approve)

    def test_auto_approve_can_be_enabled(self):
        self.assertTrue(make_config(auto_approve=True).auto_approve)


if __name__ == "__main__":
    unittest.main()
