import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pr_reviewer import claude_runner
from pr_reviewer.claude_runner import ClaudeError, extract_output, run_review

from .helpers import make_config

REVIEW = {"comments": [{"path": "a.php", "line": 1, "body": "x"}], "general": [], "report_markdown": "ok"}


class ExtractOutputTest(unittest.TestCase):
    def test_uses_structured_output(self):
        self.assertEqual(extract_output({"structured_output": REVIEW, "result": "texto"}), REVIEW)

    def test_falls_back_to_plain_json_in_result(self):
        self.assertEqual(extract_output({"result": json.dumps(REVIEW)}), REVIEW)

    def test_falls_back_to_last_fenced_json_in_result(self):
        text = f"Resumo.\n```json\n{{\"comments\": 1}}\n```\nFinal:\n```json\n{json.dumps(REVIEW)}\n```"
        self.assertEqual(extract_output({"result": text}), REVIEW)

    def test_fills_missing_optional_fields(self):
        output = extract_output({"result": "Segue: " + json.dumps({"comments": []})})
        self.assertEqual(output, {"comments": [], "general": [], "report_markdown": ""})

    def test_returns_none_without_review_json(self):
        self.assertIsNone(extract_output({"result": "Terminei a análise."}))
        self.assertIsNone(extract_output({"structured_output": {"comments": "x"}}))


class RunReviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = make_config(data_dir=self.tmp.name)
        self.sessions = Path(self.tmp.name) / "sessions"
        patcher = mock.patch.object(claude_runner, "SESSIONS_DIR", self.sessions)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_with(self, *raws):
        outputs = [(0, json.dumps(raw), "") for raw in raws]
        with mock.patch.object(claude_runner, "_run_isolated", side_effect=outputs) as run:
            try:
                return run_review(self.config, self.config.tiers[0], Path(self.tmp.name), "prompt")
            finally:
                self.commands = [call.args[0] for call in run.call_args_list]

    def test_recovers_review_from_result_text(self):
        result = self.run_with({"subtype": "success", "result": json.dumps(REVIEW), "total_cost_usd": 1.0})
        self.assertEqual(result.output, REVIEW)
        self.assertEqual(len(self.commands), 1)

    def test_resumes_session_when_structured_output_is_missing(self):
        result = self.run_with(
            {"subtype": "success", "result": "Terminei.", "total_cost_usd": 3.6},
            {"subtype": "success", "structured_output": REVIEW, "total_cost_usd": 0.1},
        )
        self.assertEqual(result.output, REVIEW)
        self.assertAlmostEqual(result.cost_usd, 3.7)
        first, recover = self.commands
        session_id = first[first.index("--session-id") + 1]
        self.assertEqual(recover[recover.index("--resume") + 1], session_id)
        self.assertEqual(recover[recover.index("--tools") + 1], "")
        for command in self.commands:
            self.assertEqual(command[command.index("--permission-mode") + 1], "dontAsk")

    def test_missing_output_after_resume_saves_raw_and_reports_result(self):
        raw = {"subtype": "success", "result": "Terminei a análise.", "total_cost_usd": 3.9}
        with self.assertRaises(ClaudeError) as caught:
            self.run_with(raw, {"subtype": "success", "result": "de novo sem JSON", "total_cost_usd": 0.1})
        self.assertAlmostEqual(caught.exception.cost_usd, 4.0)
        self.assertIn("Terminei a análise.", str(caught.exception))
        dumps = list((Path(self.tmp.name) / "failures").glob("*.json"))
        self.assertEqual([json.loads(path.read_text()) for path in dumps],
                         [{**raw, "recover_cost_usd": 0.1}])

    def test_deletes_session_files_after_run(self):
        def fake_run(command, cwd, timeout):
            session_id = command[command.index("--session-id") + 1]
            project = self.sessions / "-worktree"
            (project / session_id / "subagents").mkdir(parents=True)
            (project / f"{session_id}.jsonl").write_text("{}")
            (project / "outra-sessao.jsonl").write_text("{}")
            return 0, json.dumps({"subtype": "success", "structured_output": REVIEW}), ""

        with mock.patch.object(claude_runner, "_run_isolated", side_effect=fake_run):
            run_review(self.config, self.config.tiers[0], Path(self.tmp.name), "prompt")
        self.assertEqual([path.name for path in (self.sessions / "-worktree").iterdir()],
                         ["outra-sessao.jsonl"])


class RunIsolatedTest(unittest.TestCase):
    def test_disables_background_subagents(self):
        process = mock.Mock(returncode=0)
        process.communicate.return_value = ("{}", "")
        with mock.patch.object(claude_runner.subprocess, "Popen", return_value=process) as popen:
            claude_runner._run_isolated(["claude"], Path("."), 10)
        self.assertEqual(popen.call_args.kwargs["env"]["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"], "1")


if __name__ == "__main__":
    unittest.main()
