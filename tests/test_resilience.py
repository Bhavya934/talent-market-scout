"""Offline failure, concurrency and lifecycle checks. No live provider requests."""
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

from agent.graph import build_graph
from agent.models import SearchPlan
from agent.nodes import Workflow, ExtractionBatch, ModelUnavailable, invoke_model
from agent.preferences import LocalStore
from agent.tools import fetch
from run_cli import run, markdown
from run_web import Session, SessionError
from test_bonus import workflow
from test_workflow import FakeModel, response, row


class Sessions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = LocalStore(Path(tmp.name) / "preferences.json")
        self.s = Session(self.store, workflow)
        self.a, self.b = ("profile-a", "session-a"), ("profile-b", "session-b")

    def start(self, owner, key="a"):
        return self.s.handle(dict(action="start", workflow=key*32, query="Engineer, Texas",
                                  target=1, budget=1, use_preferences=True), owner)

    def resume(self, owner, view, answer):
        return self.s.handle(dict(action="resume", workflow=view["workflow"], token=view["token"],
                                  answer=answer), owner)

    def test_users_tabs_and_tokens(self):
        a = self.start(self.a)
        b = self.start(self.b, "b")
        tab = self.start(self.a, "c")
        self.assertEqual(len({r.pending[2]["configurable"]["thread_id"] for r in self.s.runs.values()}), 3)
        for wrong in (self.b, (self.a[0], "other")):
            with self.assertRaises(SessionError):
                self.resume(wrong, a, "Software")
        with self.assertRaises(SessionError):
            self.resume(self.a, tab | {"token": a["token"]}, "Software")
        with self.assertRaises(SessionError):
            self.resume(self.a, a, " ")
        plan = self.resume(self.a, a, "Software")
        with self.assertRaises(SessionError):
            self.resume(self.a, a, "Software")
        self.assertEqual(self.start(self.a), plan)
        self.assertEqual(self.s.handle(dict(action="status", workflow="a"*32), self.a), plan)
        self.assertEqual(self.resume(self.b, b, "Software")["kind"], "plan")
        self.assertEqual(self.resume(self.a, tab, "Software")["kind"], "plan")

    def test_concurrent_approval_and_completed_replay(self):
        plan = self.resume(self.a, self.start(self.a), "Software")
        entered, release = threading.Event(), threading.Event()

        def blocked(*args):
            entered.set()
            self.assertTrue(release.wait(5))
            return fetch(*args, post=lambda *a, **kw: response(row(1)))

        with patch("agent.tools.fetch", side_effect=blocked) as api, ThreadPoolExecutor(2) as pool:
            future = pool.submit(self.resume, self.a, plan, {})
            self.assertTrue(entered.wait(5))
            try:
                self.assertEqual(self.resume(self.a, plan, {})["kind"], "running")
                self.assertEqual(self.start(self.b, "b")["kind"], "questions")
            finally:
                release.set()
            result = future.result()
            self.assertEqual(result["kind"], "report")
            self.assertEqual(self.s.handle(dict(action="status", workflow="a"*32), self.a), result)
            with self.assertRaises(SessionError):
                self.resume(self.a, plan, {})
            api.assert_called_once()

    def test_expiry_unknown_and_bad_transition(self):
        view = self.start(self.a)
        for key in ("bad", "d"*32):
            with self.assertRaises(SessionError):
                self.s.handle(dict(action="status", workflow=key), self.a)
        with self.assertRaises(SessionError):
            self.s.handle(dict(view, action="invalid"), self.a)
        self.s.runs["a"*32].expires = 0
        self.s.cleanup()
        self.assertFalse(self.s.runs)
        with self.assertRaises(SessionError):
            self.resume(self.a, view, "Software")

    def test_preference_ownership_and_restart(self):
        for owner, currency in ((self.a, "INR"), (self.b, "USD")):
            self.s.handle(dict(action="save", preferences={"currency": currency}), owner)
        self.s = Session(self.store, workflow)
        for owner, key, currency in ((self.a, "a", "INR"), (self.b, "b", "USD")):
            plan = self.resume(owner, self.start(owner, key), "Software")
            self.assertEqual(plan["plan"]["currency"], currency)
        self.s.handle(dict(action="forget"), self.a)
        self.assertEqual(self.s.handle(dict(action="preferences"), self.b)["currency"], "USD")

    def test_answer_then_approval_override_defaults(self):
        class CurrencyModel(FakeModel):
            def with_structured_output(self, schema, method):
                chain = super().with_structured_output(schema, method)
                original = chain.invoke

                def invoke(prompt):
                    value = original(prompt)
                    if "request" in value and not value["needs_clarification"]:
                        value["request"]["currency"] = "USD"
                    return value
                return SimpleNamespace(invoke=invoke)

        self.s.factory = lambda t, b: Workflow(CurrencyModel(), "fake", t, b)
        self.s.handle(dict(action="save", preferences={"currency": "INR"}), self.a)
        plan = self.resume(self.a, self.start(self.a), "Software, use USD")
        self.assertEqual(plan["plan"]["currency"], "USD")
        with patch("agent.tools.fetch", side_effect=lambda *a: fetch(*a, post=lambda *a, **k: response(row(1)))):
            result = self.resume(self.a, plan, {"currency": "EUR"})
        self.assertEqual(result["brief"]["request"]["currency"], "EUR")
        self.assertEqual(self.s.handle(dict(action="preferences"), self.a)["currency"], "INR")

    def test_invalid_start_and_cancel(self):
        with self.assertRaises(SessionError):
            self.s.handle(dict(action="start", workflow="a"*32, query="x", target=1, budget=376), self.a)
        self.assertFalse(self.s.runs)
        a = self.start(self.a)
        self.s.handle(dict(a, action="cancel"), self.a)
        with self.assertRaises(SessionError):
            self.resume(self.a, a, "Software")

    def test_bad_preferences_and_recovery(self):
        self.store.path.write_text("{")
        self.assertEqual(LocalStore(self.store.path).read(), {})
        self.s.factory = Mock(side_effect=RuntimeError("PRIVATE"))
        failed = self.start(self.a)
        self.assertEqual(failed["kind"], "stop")
        self.assertNotIn("PRIVATE", str(failed))
        self.s.factory = workflow
        self.assertEqual(self.start(self.a, "b")["kind"], "questions")


class Provider(unittest.TestCase):
    plan = SearchPlan(title_variants=["Engineer"], location="Texas", country_code="us",
                      start_date="2026-11-01", end_date="2026-12-01", target_count=1)

    def call(self, *responses):
        post = Mock(side_effect=responses)
        with patch("agent.tools.time.sleep") as sleep:
            data = fetch(self.plan, "fake", 1, [], post)
        self.assertEqual(post.call_count, len(responses))
        self.assertEqual(data["attempt"]["retry_count"], len(responses)-1)
        return data["attempt"], sleep

    def test_transient_errors(self):
        for failure in [requests.ConnectTimeout(), requests.ReadTimeout(), requests.ConnectionError(),
                        *[response(status=n) for n in (500, 502, 503)]]:
            attempt, sleep = self.call(failure, response(row(1)))
            self.assertEqual(attempt["status"], "success")
            sleep.assert_called_once()

    def test_rate_limits(self):
        limited = response(status=429)
        limited.headers = {"Retry-After": "4"}
        attempt, sleep = self.call(limited, limited)
        self.assertEqual(attempt["status"], "failed")
        sleep.assert_called_once_with(4)
        limited.headers["Retry-After"] = "300"
        self.call(limited)[1].assert_not_called()

    def test_permanent_and_invalid(self):
        for bad in [response(status=n) for n in (400, 401, 402, 403, 422)] + [
                SimpleNamespace(status_code=200, json=lambda: {}),
                SimpleNamespace(status_code=200, json=Mock(side_effect=ValueError("PRIVATE")))]:
            attempt, sleep = self.call(bad)
            self.assertEqual(attempt["status"], "failed")
            self.assertNotIn("PRIVATE", attempt["error"])
            sleep.assert_not_called()
        self.assertEqual(self.call(response())[0]["status"], "empty")

    def test_partial_page(self):
        post = Mock(side_effect=[response(row(1), {}, None)])
        data = fetch(self.plan, "fake", 3, [], post)
        self.assertEqual(data["attempt"]["status"], "partial")
        self.assertEqual(len(data["jobs"]), 1)


class Models(unittest.TestCase):
    def test_correction_and_exhaustion(self):
        model = Mock()
        call = model.with_structured_output.return_value.invoke
        flow = Workflow(model, "fake", 1, 1)
        call.side_effect = [None, {"postings": []}]
        self.assertEqual(flow.generate(ExtractionBatch, "Read", {}).postings, [])
        self.assertIn("validation errors", call.call_args.args[0])
        call.side_effect = [{}, {"postings": "invalid"}]
        with self.assertRaises(ModelUnavailable):
            flow.generate(ExtractionBatch, "Read", {})
        self.assertEqual(call.call_count, 4)

    def test_quota(self):
        chain = Mock()
        chain.invoke.side_effect = RuntimeError("429 quota PRIVATE")
        with self.assertRaisesRegex(ModelUnavailable, "quota"):
            invoke_model(chain, "")
        chain.invoke.assert_called_once()

    def test_resource_limit_during_initial_plan(self):
        class Limited(FakeModel):
            def with_structured_output(self, schema, method):
                if schema == SearchPlan:
                    return planner
                return super().with_structured_output(schema, method)

        planner = Mock()
        planner.invoke.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED PRIVATE")
        with patch("agent.tools.fetch") as api, self.assertRaises(ModelUnavailable) as error:
            run(build_graph(Workflow(Limited(), "fake", 1, 1)), "Software Engineer, Texas")
        planner.invoke.assert_called_once()
        api.assert_not_called()
        self.assertIn("rate or quota", str(error.exception))
        self.assertNotIn("PRIVATE", str(error.exception))

    def test_bad_tools(self):
        model = FakeModel()
        model.bind_tools = Mock(return_value=Mock())
        call = model.bind_tools.return_value.invoke
        call.side_effect = [None, SimpleNamespace(tool_calls=[dict(name="search_jobs",
                            args=dict(titles=["Software Engineer"], limit=999))])]
        with patch("agent.tools.fetch") as api, self.assertRaises(ModelUnavailable):
            run(build_graph(Workflow(model, "fake", 1, 1)), "Software Engineer, Texas")
        api.assert_not_called()
        self.assertEqual(call.call_count, 2)

    def test_expansion_model_failure_preserves_first_attempt(self):
        class BrokenExpansion(FakeModel):
            def with_structured_output(self, schema, method):
                chain = super().with_structured_output(schema, method)
                original = chain.invoke

                def invoke(prompt):
                    if schema == SearchPlan and json.loads(prompt.split("Input data:")[1])["previous"]:
                        raise RuntimeError("quota")
                    return original(prompt)
                return SimpleNamespace(invoke=invoke)

        with patch("agent.tools.fetch", side_effect=lambda *a: fetch(*a, post=lambda *a, **k: response(row(1)))) as api:
            b = run(build_graph(Workflow(BrokenExpansion(), "fake", 2, 3)), "Software Engineer, Texas")
        api.assert_called_once()
        self.assertEqual(b.statistics.relevant_count, 1)
        self.assertIn("Expansion stopped", markdown(b))
        self.assertIn("incomplete", b.insights[0].confidence_reason)

    def test_tool_correction_before_fetch(self):
        model = FakeModel()
        model.bind_tools = Mock(return_value=Mock())
        model.bind_tools.return_value.invoke.side_effect = [
            SimpleNamespace(tool_calls=[]),
            SimpleNamespace(tool_calls=[dict(name="search_jobs", args=dict(titles=["Software Engineer"]))])]
        with patch("agent.tools.fetch", side_effect=lambda *a: fetch(*a, post=lambda *a, **k: response(row(1)))) as api:
            b = run(build_graph(Workflow(model, "fake", 1, 1)), "Software Engineer, Texas")
        api.assert_called_once()
        self.assertEqual(b.statistics.relevant_count, 1)

    def test_reverse_worker_completion(self):
        later_finished = threading.Event()
        order = []

        class Reverse(Workflow):
            def analyze(self, task):
                first = next(iter(task["texts"]))
                if first == "theirstack:1" and not later_finished.wait(5):
                    raise AssertionError("Workers did not overlap")
                result = super().analyze(task)
                order.append(first)
                later_finished.set()
                return result

        jobs = [row(i) | dict(description="Python "+"x"*3900) for i in range(1, 11)]
        with patch("agent.tools.fetch", side_effect=lambda *a: fetch(*a, post=lambda *a, **k: response(*jobs))):
            b = run(build_graph(Reverse(FakeModel(), "fake", 10, 10)), "Software Engineer, Texas")
        self.assertEqual(order, ["theirstack:6", "theirstack:1"])
        self.assertEqual([s.posting_id for s in b.sources], [f"theirstack:{i}" for i in range(1, 11)])
        self.assertEqual(b.statistics.skills[0].count, 10)

    def test_batch_ids(self):
        model = Mock()
        flow = Workflow(model, "fake", 1, 1)
        for ids in ([], ["wrong"], ["ad0", "ad0"]):
            model.with_structured_output.return_value.invoke.return_value = dict(
                postings=[dict(posting_id=k, is_relevant=True, skills=[]) for k in ids])
            result = flow.analyze(dict(texts={"job": "Python"}, request={}))
            self.assertIn("job", result["analysis_warnings"][0])

    @patch("agent.nodes.time.sleep")
    def test_parallel_partial_failure(self, sleep):
        class Unstable(FakeModel):
            def with_structured_output(self, schema, method):
                chain = super().with_structured_output(schema, method)
                original = chain.invoke

                def invoke(prompt):
                    if schema == ExtractionBatch:
                        text = str(json.loads(prompt.split("Input data:")[1])["ads"])
                        if "timeout" in text:
                            raise TimeoutError()
                        if "quota" in text:
                            raise RuntimeError("429 quota PRIVATE")
                    return original(prompt)
                return SimpleNamespace(invoke=invoke)

        for bad in (["timeout"], ["timeout", "quota"], ["timeout", "quota", "timeout"]):
            labels = bad + ["valid"]*(3-len(bad))
            jobs = [row(i+1) | dict(description=labels[i//5]+" Python "+"x"*3900) for i in range(15)]
            with patch("agent.tools.fetch", side_effect=lambda *a: fetch(
                    *a, post=lambda *args, **kwargs: response(*jobs))) as api:
                b = run(build_graph(Workflow(Unstable(), "fake", 15, 15)), "Software Engineer, Texas")
            api.assert_called_once()
            self.assertEqual(b.statistics.relevant_count, 15-5*len(bad))
            self.assertEqual(b.coverage.analyzed, 15-5*len(bad))
            self.assertEqual(b.coverage.omitted, 5*len(bad))
            self.assertEqual((b.coverage.partial_matches, b.coverage.rejected), (0, 0))
            self.assertTrue(b.coverage.incomplete)
            self.assertEqual(len(b.run_notes.warnings), len(bad))
            self.assertNotIn("PRIVATE", b.model_dump_json())
            for warning in b.run_notes.warnings:
                self.assertIn(warning, markdown(b))
            self.assertIn("Incomplete retrieval", markdown(b))
            if b.insights:
                self.assertIn("incomplete", b.insights[0].confidence_reason)
