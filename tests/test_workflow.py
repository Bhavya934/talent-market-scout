import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent.graph import build_graph
from agent.models import ClarificationDecision, MarketBrief, SearchPlan
from agent.nodes import ExtractionBatch, Workflow, batches, ground, invoke_model
from agent.tools import fetch, normalize
from run_cli import export, run


def row(key):
    return dict(id=key, job_title="Software Engineer", company=f"Group {key}", location="Texas",
                description="Python required", min_annual_salary=key * 10000,
                max_annual_salary=key * 10000 + 10000, salary_currency="USD",
                salary_string_raw="annual range")


def response(*rows, status=200):
    return SimpleNamespace(status_code=status, json=lambda: {"data": list(rows)})


class FakeModel:
    def with_structured_output(self, schema, method):
        def invoke(prompt):
            data = json.loads(prompt.split("Input data:")[1])
            if schema == ClarificationDecision:
                vague = data["original"] == "Engineer, Texas" and not any(
                    a["answer"].split(",")[0] == "Software" for a in data["answers"])
                return dict(request=dict(role="Engineer" if vague else "Software Engineer", location="Texas"),
                            needs_clarification=vague, questions=["Discipline?"] if vague else [])
            if schema == SearchPlan:
                return dict(title_variants=["Software Engineer"], location="Texas", country_code="us",
                            start_date=data["start_date"], end_date=data["end_date"],
                            target_count=data["target_count"])
            assert schema == ExtractionBatch
            return dict(postings=[dict(posting_id=k, skills=["Python"], is_relevant=True,
                                       evidence_snippets=["Python"]) for k in data["ads"]])
        return SimpleNamespace(invoke=invoke)

    def bind_tools(self, tools, tool_choice):
        return SimpleNamespace(invoke=lambda _: SimpleNamespace(tool_calls=[
            dict(name=tool_choice, args=dict(titles=["Software Engineer"]))]))


def app():
    return build_graph(Workflow(FakeModel(), "fake", 5, 8))


class WorkflowTests(unittest.TestCase):
    def test_unmentioned_skills_excluded(self):
        raw = ExtractionBatch(postings=[dict(posting_id="ad0", is_relevant=True,
                                             skills=["SQL", "Python", "JS", "JavaScript"])])
        result = ground(raw, {"ad0": ("job", "MySQL, JS and JavaScript")})
        self.assertEqual(result.postings[0].skills, ["JavaScript"])

    @patch("agent.nodes.time.sleep")
    def test_gemini_timeout_retry(self, sleep):
        chain = Mock()
        chain.invoke.side_effect = [TimeoutError(), "ok"]
        self.assertEqual(invoke_model(chain, "test"), "ok")
        sleep.assert_called_once()

    def test_partial_page_failure(self):
        plan = SearchPlan(title_variants=["Analyst"], location="Texas", country_code="us",
                          start_date="2026-11-01", end_date="2026-12-01", target_count=30)
        post = Mock(side_effect=[response(*(row(i) for i in range(1, 16))), response(status=403)])
        result = fetch(plan, "fake", 30, [], post)
        self.assertEqual(result["attempt"]["status"], "partial")
        self.assertEqual(len(result["jobs"]), 15)
        self.assertEqual(post.call_args.kwargs["json"]["page"], 1)
        self.assertEqual(post.call_args.kwargs["json"]["limit"], 15)

    @patch("agent.tools.fetch", side_effect=lambda *args: fetch(*args, post=lambda *a, **k:
           response(*(row(i) for i in range(1, 6)))))
    def test_pause_resume_and_exports(self, search):
        result = run(app(), "Engineer, Texas", lambda _: "Software")
        self.assertEqual(result.run_notes.clarifications[0].answer, "Software")
        self.assertEqual(result.statistics.compensation.median, 35000)
        self.assertEqual(result.recommendations.salary_band.minimum, 25000)
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "run"
            export(result, folder)
            self.assertEqual(result, MarketBrief.model_validate_json((folder / "brief.json").read_text()))
            self.assertIn("35,000", (folder / "brief.md").read_text(encoding="utf-8"))
        search.assert_called_once()

    def test_expansions_and_duplicates(self):
        post = Mock(side_effect=[response(row(1), row(1)), response(), response(row(2))])
        with patch("agent.tools.fetch", side_effect=lambda *a: fetch(*a, post=post)):
            result = run(app(), "Software Engineer, Texas", lambda _: self.fail())
        self.assertEqual(result.run_notes.search_expansions, 2)
        self.assertEqual(result.statistics.duplicates_removed, 1)
        self.assertEqual(result.statistics.relevant_count, 2)
        self.assertEqual(result.statistics.skills[0].count, 2)
        self.assertIsNone(result.recommendations.salary_band)

    def test_bounded_questions(self):
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            run(app(), "Engineer, Texas", lambda _: "unsure")

    @patch("agent.tools.time.sleep")
    def test_failure(self, sleep):
        post = Mock(return_value=response(status=429))
        with patch("agent.tools.fetch", side_effect=lambda *a: fetch(*a, post=post)):
            result = run(app(), "Software Engineer, Texas")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(result.status, "insufficient_evidence")
        self.assertEqual(result.run_notes.search_attempts[0].status, "failed")

    def test_normalization_and_batches(self):
        warnings = []
        self.assertIsNone(normalize(row(1) | {"min_annual_salary": -1}, warnings).salary)
        self.assertTrue(warnings)
        self.assertEqual([len(x) for x in batches([dict(posting_id=str(i)) for i in range(450)])],
                         [200, 200, 50])
