import unittest

from pr_reviewer import messages
from pr_reviewer.diff import parse_patch, parse_pull_files
from pr_reviewer.review import UnsafeReview, body_only_payload, build_review, shorten

PATCH = """@@ -10,4 +10,5 @@ class Foo
 context10
-removed
+added11
+added12
 context13
@@ -40,2 +41,3 @@ class Bar
 context41
+added42
 context43
\\ No newline at end of file"""

SUGGESTION = "```suggestion\n$x = 1;\n```"


class ParsePatchTest(unittest.TestCase):
    def test_right_side_lines_include_added_and_context(self):
        file_diff = parse_patch("a.php", PATCH)
        self.assertEqual(sorted(file_diff.right_lines), [10, 11, 12, 13, 41, 42, 43])

    def test_same_hunk_rejects_ranges_across_hunks(self):
        file_diff = parse_patch("a.php", PATCH)
        self.assertTrue(file_diff.same_hunk(11, 13))
        self.assertFalse(file_diff.same_hunk(12, 42))

    def test_file_without_patch_has_no_lines(self):
        self.assertEqual(parse_patch("img.png", None).right_lines, {})

    def test_removed_files_are_skipped(self):
        diffs = parse_pull_files([{"filename": "gone.php", "status": "removed", "patch": PATCH}])
        self.assertEqual(diffs, {})


class BuildReviewTest(unittest.TestCase):
    def setUp(self):
        self.diffs = {"a.php": parse_patch("a.php", PATCH)}
        self.globs = ("*.lock",)

    def build(self, comments=(), general=()):
        output = {"comments": list(comments), "general": list(general), "report_markdown": ""}
        return build_review(output, self.diffs, "abcdef1234", self.globs)

    def test_valid_line_becomes_inline_comment(self):
        plan = self.build([{"path": "a.php", "line": 11, "body": "Pode dar null aqui."}])
        self.assertEqual(plan.inline, 1)
        self.assertEqual(plan.payload["comments"][0],
                         {"path": "a.php", "line": 11, "side": "RIGHT", "body": "Pode dar null aqui."})
        self.assertEqual(plan.payload["commit_id"], "abcdef1234")

    def test_line_outside_diff_moves_to_body_without_suggestion(self):
        plan = self.build([{"path": "a.php", "line": 99, "body": f"Falta guard. {SUGGESTION}"}])
        self.assertEqual(plan.inline, 0)
        self.assertEqual(plan.moved_to_body, 1)
        self.assertIn("`a.php:99` — Falta guard.", plan.payload["body"])
        self.assertNotIn("suggestion", plan.payload["body"])

    def test_unknown_file_moves_to_body(self):
        plan = self.build([{"path": "other.php", "line": 1, "body": "Cuidado."}])
        self.assertEqual(plan.moved_to_body, 1)

    def test_ignored_file_is_dropped(self):
        plan = self.build([{"path": "composer.lock", "line": 1, "body": "x"}])
        self.assertEqual(plan.inline + plan.moved_to_body, 0)
        self.assertEqual(len(plan.dropped), 1)

    def test_valid_multiline_keeps_range(self):
        plan = self.build([{"path": "a.php", "line": 12, "start_line": 11,
                            "body": f"Simplifica. {SUGGESTION}"}])
        comment = plan.payload["comments"][0]
        self.assertEqual((comment["start_line"], comment["line"]), (11, 12))
        self.assertIn("```suggestion", comment["body"])

    def test_invalid_range_falls_back_to_single_line_without_suggestion(self):
        plan = self.build([{"path": "a.php", "line": 42, "start_line": 12,
                            "body": f"Simplifica. {SUGGESTION}"}])
        comment = plan.payload["comments"][0]
        self.assertNotIn("start_line", comment)
        self.assertEqual(comment["body"], "Simplifica.")

    def test_no_findings_posts_all_good(self):
        plan = self.build()
        self.assertEqual(plan.payload["body"], messages.ALL_GOOD)
        self.assertEqual(plan.payload["comments"], [])

    def test_no_findings_plan_is_clean(self):
        self.assertTrue(self.build().is_clean)

    def test_any_finding_plan_is_not_clean(self):
        self.assertFalse(self.build(general=["x"]).is_clean)
        self.assertFalse(self.build([{"path": "a.php", "line": 11, "body": "Pode dar null."}]).is_clean)

    def test_general_findings_accept_objects(self):
        plan = self.build(general=[{"body": "Faltou guard.", "severity": "AJUSTA"}, "Texto solto."])
        self.assertIn("- Faltou guard.", plan.payload["body"])
        self.assertIn("- Texto solto.", plan.payload["body"])

    def test_general_findings_go_to_body(self):
        plan = self.build(general=["Faltou teste de regressão."])
        self.assertIn("- Faltou teste de regressão.", plan.payload["body"])

    def test_body_only_payload_flattens_inline_comments(self):
        plan = self.build([{"path": "a.php", "line": 11, "body": "Pode dar null."}])
        payload = body_only_payload(plan)
        self.assertNotIn("comments", payload)
        self.assertIn("`a.php:11` — Pode dar null.", payload["body"])


class SafetyTest(unittest.TestCase):
    setUp = BuildReviewTest.setUp
    build = BuildReviewTest.build

    def test_secret_in_comment_blocks_review(self):
        with self.assertRaises(UnsafeReview):
            self.build([{"path": "a.php", "line": 11, "body": "chave sk-ant-" + "x" * 30}])

    def test_secret_in_general_blocks_review(self):
        with self.assertRaises(UnsafeReview):
            self.build(general=["-----BEGIN RSA PRIVATE KEY-----"])

    def test_mentions_are_neutralized_outside_code(self):
        plan = self.build([{"path": "a.php", "line": 11, "body": "Fala com @dev1 sobre `@Inject`."}])
        body = plan.payload["comments"][0]["body"]
        self.assertIn("@\u200bdev1", body)
        self.assertIn("`@Inject`", body)

    def test_inline_comments_are_capped(self):
        comments = [{"path": "a.php", "line": 11, "body": f"Achado {i}."} for i in range(30)]
        plan = self.build(comments)
        self.assertEqual(plan.inline, 25)
        self.assertEqual(plan.moved_to_body, 5)


class ShortenTest(unittest.TestCase):
    def test_cuts_at_last_sentence_within_limit(self):
        self.assertEqual(shorten("Primeira frase. Segunda frase longa.", 20), "Primeira frase.")

    def test_short_text_is_unchanged(self):
        self.assertEqual(shorten("Curto."), "Curto.")


if __name__ == "__main__":
    unittest.main()
