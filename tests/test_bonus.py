import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from test_workflow import FakeModel, response, row
from agent.graph import build_graph
from agent.nodes import Workflow, ExtractionBatch
from agent.preferences import LocalStore
from agent.tools import fetch
from run_cli import run
from run_web import Session


def workflow(target, budget):
    return Workflow(FakeModel(), "fake", target, budget)


def start(session, query="Engineer, Texas"):
    return session.handle(dict(action="start", query=query, target=3, budget=5, use_preferences=True))


def resume(session, pause, answer):
    return session.handle(dict(action="resume", token=pause["token"], answer=answer))


class BonusTests(unittest.TestCase):
    def test_cli_unchanged_approval(self):
        with patch("agent.tools.fetch", side_effect=lambda *a: fetch(
                *a, post=lambda *args, **kw: response(row(1)))) as api, patch("builtins.print"):
            brief = run(build_graph(workflow(1, 1)), "Software Engineer, Texas",
                        read=lambda _: "", review=True)
            self.assertEqual(brief.statistics.relevant_count, 1)
            api.assert_called_once()

    def test_malformed_output_retried(self):
        from unittest.mock import Mock
        model = Mock()
        invoke = model.with_structured_output.return_value.invoke
        invoke.side_effect = [{"postings": "invalid"}, {"postings": []}]
        result = Workflow(model, "fake", 1, 1).generate(ExtractionBatch, "Extract", {})
        self.assertEqual(result.postings, [])
        self.assertEqual(invoke.call_count, 2)

    def test_review_and_memory(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "settings.json"
            store = LocalStore(path)
            store.save(dict(work_mode="Remote", currency="USD"))
            session = Session(LocalStore(path), workflow)
            with patch("agent.tools.fetch", side_effect=lambda *args: fetch(
                    *args, post=lambda *a, **kw: response(row(1)))) as api:
                question = start(session)
                self.assertEqual(question["kind"], "questions")
                plan = resume(session, question, "Software")
                self.assertEqual(plan["plan"]["currency"], "USD")
                self.assertEqual(plan["plan"]["work_mode"], "Remote")
                retry = resume(session, plan, {"target_count": 100})
                self.assertTrue(retry["error"])
                api.assert_not_called()
                result = resume(session, retry, {"target_count": 1, "currency": "INR"})
                self.assertEqual(result["kind"], "report")
                self.assertEqual(result["brief"]["request"]["currency"], "INR")
                self.assertEqual(api.call_args.args[2], 1)
                with self.assertRaises(ValueError):
                    resume(session, retry, {})
                api.assert_called_once()
            self.assertEqual(LocalStore(path).read()["currency"], "USD")
            session.handle({"action": "forget"})
            self.assertEqual(LocalStore(path).read(), {})

    def test_cancel(self):
        session = Session(LocalStore(), workflow)
        with patch("agent.tools.fetch") as api:
            plan = start(session, "Software Engineer, Texas")
            session.handle(dict(action="cancel", token=plan["token"]))
            with self.assertRaises(ValueError):
                resume(session, plan, {})
            api.assert_not_called()

    def test_expansion_review(self):
        session = Session(LocalStore(), workflow)
        with patch("agent.tools.fetch", side_effect=lambda *args: fetch(
                *args, post=lambda *a, **kw: response())) as api:
            plan = start(session, "Software Engineer, Texas")
            next_plan = resume(session, plan, {})
            self.assertEqual(next_plan["expansion"], 1)
            invalid = resume(session, next_plan, {"location": "London"})
            self.assertTrue(invalid["error"])
            api.assert_called_once()

    def test_parallel_analysis_over_200(self):
        # Multiple batches must actually overlap to release the barrier.
        barrier = threading.Barrier(2, timeout=5)
        threads = set()
        first_pair = threading.Semaphore(2)

        class ParallelModel(FakeModel):
            def with_structured_output(self, schema, method):
                chain = super().with_structured_output(schema, method)
                if schema == ExtractionBatch:
                    original = chain.invoke

                    def invoke(prompt):
                        threads.add(threading.get_ident())
                        if first_pair.acquire(blocking=False):
                            barrier.wait()
                        return original(prompt)
                    chain.invoke = invoke
                return chain

        def page(*args, **kwargs):
            body = kwargs["json"]
            first = len(body["job_id_not"]) + body["page"] * body["limit"] + 1
            return response(*(row(i) | {"description": "Python " + "x" * 500}
                              for i in range(first, first + body["limit"])))

        with patch("agent.tools.fetch", side_effect=lambda *args: fetch(*args, post=page)):
            brief = run(build_graph(Workflow(ParallelModel(), "fake", 225, 225)),
                        "Software Engineer, Texas")
        self.assertGreaterEqual(len(threads), 2)
        self.assertEqual(brief.statistics.relevant_count, 225)
        self.assertEqual(brief.statistics.skills[0].count, 225)
