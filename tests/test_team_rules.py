import tempfile
import unittest
from pathlib import Path

from pr_reviewer import feedback, team_rules
from pr_reviewer.claude_runner import build_prompt
from pr_reviewer.review import build_review
from pr_reviewer.diff import parse_pull_files
from pr_reviewer.state import State

REPOS = ("greenn-company/greenn-adm", "greenn-company/greenn-back")
RULE_FILE = """---
title: Util fora do context
severity: BLOQUEIA
repos: greenn-adm
paths: src/*
reference: folder-structure.md Regra 7
---
Util de domínio fica em src/context/<dominio>/.
"""


class TeamRulesTest(unittest.TestCase):
    def setUp(self):
        self.state = State(":memory:")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / "util-fora.md").write_text(RULE_FILE)

    def test_file_rule_applies_only_to_its_repo_and_paths(self):
        rule = team_rules.load_file_rules(self.dir)[0]
        self.assertEqual((rule.id, rule.severity, rule.repos), ("util-fora", "BLOQUEIA", ("greenn-adm",)))
        self.assertTrue(rule.applies_to("greenn-company/greenn-adm", ["src/utils/x.ts"]))
        self.assertFalse(rule.applies_to("greenn-company/greenn-back", ["src/utils/x.ts"]))
        self.assertFalse(rule.applies_to("greenn-company/greenn-adm", ["tests/x.ts"]))

    def test_invalid_file_is_skipped(self):
        (self.dir / "quebrada.md").write_text("sem cabeçalho")
        self.assertEqual([rule.id for rule in team_rules.load_file_rules(self.dir)], ["util-fora"])

    def test_ui_rule_crud_and_inactive_rules_are_not_applied(self):
        rule = team_rules.create(self.state.query, {"title": "Sem comentário", "severity": "ajusta",
                                                    "body": "Não comente o que o código faz.",
                                                    "repos": ["greenn-back"]}, REPOS)
        self.assertEqual((rule.id, rule.severity, rule.origin), ("ui-1", "AJUSTA", "interface"))
        applied = team_rules.applicable(self.state.query, "greenn-company/greenn-back", ["a.php"], self.dir)
        self.assertEqual([item.id for item in applied], ["ui-1"])
        team_rules.update(self.state.query, "ui-1", {"active": False}, REPOS)
        self.assertEqual(team_rules.applicable(self.state.query, "greenn-company/greenn-back", ["a.php"], self.dir), [])
        team_rules.delete(self.state.query, "ui-1")
        self.assertEqual(team_rules.load_db_rules(self.state.query), [])

    def test_validation_rejects_bad_input(self):
        for data in ({"title": "ok ok", "severity": "PRE-EXISTENTE", "body": "texto longo o bastante"},
                     {"title": "x", "severity": "BLOQUEIA", "body": "texto longo o bastante"},
                     {"title": "ok ok", "severity": "BLOQUEIA", "body": "curto"},
                     {"title": "ok ok", "severity": "BLOQUEIA", "body": "texto longo o bastante", "repos": ["outro"]}):
            with self.assertRaises(team_rules.InvalidRule):
                team_rules.create(self.state.query, data, REPOS)
        with self.assertRaises(team_rules.InvalidRule):
            team_rules.delete(self.state.query, "util-fora")

    def test_rules_go_into_the_prompt(self):
        rules = team_rules.load_file_rules(self.dir)
        prompt = build_prompt(1, "abc", "main", [], rules_section=team_rules.render(rules))
        self.assertIn("[util-fora] Util fora do context (BLOQUEIA)", prompt)
        self.assertIn("folder-structure.md Regra 7", prompt)
        self.assertNotIn("{rules_section}", build_prompt(1, "abc", "main", []))
        self.assertNotIn("Regras do time", build_prompt(1, "abc", "main", []))

    def test_rule_findings_are_tracked_per_rule(self):
        files = [{"filename": "src/a.ts", "status": "added", "patch": "@@ -0,0 +1,2 @@\n+one\n+two"}]
        output = {"comments": [{"path": "src/a.ts", "line": 1, "body": "Tira o comentário.",
                                "severity": "BLOQUEIA", "source": "regras", "rule": "util-fora"}],
                  "general": [], "report_markdown": ""}
        plan = build_review(output, parse_pull_files(files), "abc", ())
        self.assertEqual(plan.inline_meta[0]["skill"], "regra:util-fora")
        feedback.record(self.state.execute, 1, "review", "auto", "o/r", 1, "abc", "src/a.ts", 1,
                        "BLOQUEIA", "regra:util-fora", "sonnet")
        self.state.execute("UPDATE posted_comments SET code_changed = 1")
        self.assertEqual(team_rules.stats(self.state.query)["util-fora"]["useful"], 1)

    def test_shipped_rule_files_are_valid(self):
        rules = team_rules.load_file_rules()
        self.assertEqual(len(rules), len(list(team_rules.RULES_DIR.glob("*.md"))))


if __name__ == "__main__":
    unittest.main()
