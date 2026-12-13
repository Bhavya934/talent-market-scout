"""Independent evidence-policy checks using only synthetic records."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent.geography import geography
from agent.graph import build_graph
from agent.models import ClarificationDecision, HiringRequest
from agent.nodes import Workflow, merge_answer
from agent.skills import mention
from agent.tools import fetch
from run_cli import run
from test_market_reliability import ad, brief
from test_retrieval import Model, execute, request
from test_workflow import row, response


def change(answer, previous=None, question="Which city?", **proposal):
    old = dict(role="Backend developer", location="Texas", region="Texas", country_code="us",
               seniority="Senior", minimum_years=5, required_skills=["Python", "AWS"])
    state = (previous or old) | dict(clarifications=[dict(questions=[question], answer=answer)])
    return merge_answer(state, HiringRequest(**proposal))[0]


class EvidencePolicy(unittest.TestCase):
    def test_unsupported_endpoint(self):
        for text, low, high in [("$80k", 80000, 900000), ("$90,000", 5000, 90000),
                                ("$80k–$110k", 80000, 80000), ("$80k–$110k", 80, 110),
                                ("$110k to $80k", 80000, 110000), ("$80k plus $10k bonus", 10000, 80000)]:
            with self.subTest(text=text):
                b = brief([ad(i, low, max_salary=high, salary_string_raw=text) for i in range(5)])
                self.assertIsNone(b.recommendations.salary_band)
                p = b.statistics.compensation
                self.assertEqual((p.sample_size, p.median, p.p25, p.p75), (0, None, None, None))
                self.assertEqual(b.sources[0].salary_evidence["max_salary"], high)
                self.assertTrue(p.exclusions)

    def test_money_without_pay(self):
        for raw in ["Company raised $100,000.", "Salary is not available. $100,000.",
                    "Pay is confidential ($100,000).", "Salary withheld. $100,000",
                    "Our company raised $10 million.", "Manage an annual budget of $500,000.",
                    "Experience managing accounts worth $200,000.", "Annual company revenue exceeds $5 million.",
                    "Relocation allowance of $5,000.", "Signing bonus of $10,000.", "Equipment allowance of $1,500.",
                    "Salary information is confidential.", "The employer has not provided a salary range.",
                    "Pay will be discussed during the interview."]:
            with self.subTest(raw=raw):
                b = brief([ad(i, 100000, salary_string_raw=raw) for i in range(5)])
                self.assertEqual(b.statistics.compensation.disclosure_percentage, 0)
                self.assertIsNone(b.recommendations.salary_band)

    def test_supported_pay(self):
        for raw, lo, hi, code, period in [
            ("$80K per year", 80000, 80000, "USD", "year"),
            ("$900,000", 900000, 900000, "USD", "year"),
            ("$80k–$110k", 80000, 110000, "USD", "year"),
            ("$80,000 to $110,000 annually", 80000, 110000, "USD", "year"),
            ("USD 80,000–110,000", 80000, 110000, "USD", "year"),
            ("₹8–12 LPA", 800000, 1200000, "INR", "year"),
            ("₹8,00,000–₹12,00,000", 800000, 1200000, "INR", "year"),
            ("£45,000 per annum", 45000, 45000, "GBP", "year"),
            ("$40–$60 per hour", 40, 60, "USD", "hour"),
            ("Annual base salary: $95,000.", 95000, 95000, "USD", "year"),
            ("Base compensation ranges from $80k to $120k.", 80000, 120000, "USD", "year"),
            ("Salary $100,000 plus a $10,000 bonus.", 100000, 100000, "USD", "year"),
            ("The company raised $5 million and offers an annual salary of $90,000.", 90000, 90000, "USD", "year")]:
            with self.subTest(raw=raw):
                p = brief([ad(1, lo, period, code, max_salary=hi, salary_string_raw=raw)]).statistics.compensation
                self.assertEqual(p.individual_observation, (lo + hi) / 2)

    def test_skill_strength(self):
        for mandatory, positive, phrases in [
            (True, True, ["Python is required.", "Candidates must know Python.", "Strong Python experience is essential.",
                          "Minimum three years of Python experience.", "Proficiency in Python is mandatory."]),
            (False, True, ["Python is a nice-to-have.", "Python is nice to have.",
                           "Python experience would be advantageous.", "Familiarity with Python is a plus.",
                           "Python is preferred but not mandatory.", "Exposure to Python would be beneficial.",
                           "Experience with Python or Java.", "Knowledge of at least one of Python, Java or Go.",
                           "Our team uses Python and JavaScript.", "Python is not the only language we use.",
                           "No prior Python experience is required, although familiarity with it is a plus."]),
            (False, False, ["No experience required with Python.", "Prior Python knowledge is not necessary.",
                            "You do not need Python experience.", "Candidates without Python experience may apply.",
                            "Python is no longer required.", "Experience in Python is unnecessary.",
                            "We do not expect familiarity with Python."])]:
            for phrase in phrases:
                with self.subTest(phrase=phrase):
                    self.assertEqual(bool(mention("Python", phrase, required=True)), mandatory)
                    self.assertEqual(bool(mention("Python", phrase)), positive)

    def test_skill_screening_graph(self):
        jobs = [row(i) | dict(description=t) for i, t in enumerate([
            "Python is a nice-to-have.", "No experience required with Python.", "Python required. Python required."], 1)]
        b, _, _ = execute(request("Software Engineer", "Texas", "us", required_skills=["Python"]),
                          [response(*jobs), response(), response()], target=3)
        self.assertEqual([s.posting_id for s in b.sources], ["theirstack:3"])
        self.assertEqual(b.statistics.skills[0].count, 1)

    def test_unrelated_changes(self):
        r = change("Austin.", location="Austin", city="Austin", role="Designer", seniority="Junior",
                   minimum_years=2, required_skills=["Java"])
        self.assertEqual((r["city"], r["region"], r["seniority"], r["minimum_years"], r["role"],
                          r["required_skills"]), ("Austin", "Texas", "Senior", 5, "Backend developer", ["Python", "AWS"]))

    def test_voluntary_corrections(self):
        for reply, proposal, expected in [
            ("AWS is no longer required.", dict(required_skills=["Python"]), dict(required_skills=["Python"])),
            ("Python is no longer necessary.", {}, dict(required_skills=["AWS"])),
            ("Actually, make it a junior position.", dict(seniority="Junior"), dict(seniority="Junior")),
            ("Two years of experience instead.", dict(minimum_years=2), dict(minimum_years=2)),
            ("Any experience level is fine.", {}, dict(minimum_years=None)),
            ("Replace Python with Java.", dict(required_skills=["Java"]), dict(required_skills=["AWS", "Java"])),
            ("Keep Python but make AWS optional.", {}, dict(required_skills=["Python"], preferred_skills=["AWS"])),
            ("Austin, and add Docker as a required skill.", dict(city="Austin", location="Austin", required_skills=["Docker"]),
             dict(city="Austin", required_skills=["Python", "AWS", "Docker"])),
            ("Everything else remains the same.", dict(seniority="Junior"), dict(seniority="Senior")),
            ("Remote or hybrid would work.", dict(allowed_modes=["Remote", "Hybrid"]), dict(allowed_modes=["Remote", "Hybrid"]))]:
            with self.subTest(reply=reply):
                result = change(reply, **proposal)
                self.assertEqual({k: result[k] for k in expected}, expected)

    def test_relax_city(self):
        first = change("Austin.", city="Austin", location="Austin")
        for answer in ["Actually, anywhere in Texas is acceptable.", "I don't have a preference."]:
            r = change(answer, first)
            self.assertEqual((r["location"], r["region"], r["city"], r["minimum_years"]), ("Texas", "Texas", None, 5))

    def test_rephrased_evidence(self):
        jobs = [ad(i, 80000, salary_string_raw=raw) for i, raw in enumerate([
            "The grant was $110K. Annual base salary of $80k.", "Salary $80k; salary $110k",
            "A signing award of $80k.", "Hourly pay: $80K", "Base Pay: $80K plus $110k in commissions"])]
        pay = brief(jobs).statistics.compensation
        self.assertEqual(pay.supporting_posting_ids, ["theirstack:0", "theirstack:4"])
        self.assertEqual((pay.median, pay.p25, pay.p75), (80000,) * 3)
        for phrase in ["No SQL experience is needed, Python is mandatory.",
                       "SQL is preferred, while Python is mandatory.", "Python a MUST, SQL preferred."]:
            self.assertTrue(mention("Python", phrase, required=True))
            self.assertFalse(mention("SQL", phrase, required=True))
        for phrase in ["No need for AWS anymore.", "We no longer need AWS.", "AWS can be dropped."]:
            self.assertEqual(change(phrase)["required_skills"], ["Python"])
        self.assertEqual(change("Swap AWS for Azure.", required_skills=["Azure"])["required_skills"],
                         ["Python", "Azure"])

    def test_remote_exclusions_across_markets(self):
        for code, place, text, status in [
            ("us", "Texas", "Remote across the US. Residents of Texas cannot apply.", "mismatch"),
            ("us", "Texas", "Applicants in TX are ineligible.", "mismatch"),
            ("us", "Texas", "Residency in Florida is mandatory.", "mismatch"),
            ("us", "Texas", "Open only to residents of WA.", "mismatch"),
            ("in", "India", "Candidates must currently reside in Canada.", "mismatch"),
            ("gb", "London", "Remote within the United Kingdom.", "confirmed"),
            ("us", "Ohio", "Must currently live in NJ or in OH.", "confirmed"),
            ("us", "Ohio", "Must reside in an approved county.", "partial")]:
            with self.subTest(text=text):
                result = geography(dict(location=place, country_code=code), dict(location=place),
                                   HiringRequest(work_mode="Remote"), text)
                self.assertEqual(result[0], status)

    def test_two_resumes_then_approved_expansion(self):
        req = request("Risk Analyst", "Texas", "us", region="Texas", seniority="Senior",
                      minimum_years=5, required_skills=["Python", "AWS"], work_mode="Remote")

        class Proposal(Model):
            def with_structured_output(self, schema, method):
                if schema != ClarificationDecision:
                    return super().with_structured_output(schema, method)

                def invoke(prompt):
                    turns = len(json.loads(prompt.split("Input data:")[1])["answers"])
                    questions = [["Which city?"], ["Is AWS mandatory?"], []][turns]
                    proposal = req if not turns else req | dict(city="Austin", location="Austin",
                                                               minimum_years=2, seniority="Junior")
                    return dict(request=proposal, needs_clarification=bool(questions), questions=questions)
                return SimpleNamespace(invoke=invoke)

        good = row(1) | dict(job_title="Senior Risk Analyst", location="Austin, TX", remote=True,
                             description="5 years of experience. Python mandatory.")
        bad = good | dict(id=2, description=good["description"] + " California residency required.")
        post = Mock(side_effect=[response(bad), response(good)])
        answers = iter(["Austin.", "AWS is no longer required.", json.dumps(dict(title_variants=["Senior Risk Analyst"])), ""])
        with patch("agent.tools.fetch", side_effect=lambda *a: fetch(*a, post=post)), patch("builtins.print"):
            b = run(build_graph(Workflow(Proposal(req), "fake", 1, 3)),
                    "Senior remote risk analyst in Texas, Python and AWS, five years of experience.",
                    lambda _: next(answers), review=True)
        self.assertEqual((b.request.seniority, b.request.minimum_years, b.request.required_skills), ("Senior", 5, ["Python"]))
        self.assertEqual(len(b.run_notes.clarifications), 2)
        self.assertEqual([x.status for x in b.run_notes.assessments], ["mismatch", "confirmed"])
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args_list[0].kwargs["json"]["job_description_contains_or"], ["Python"])
        for call in post.call_args_list:
            self.assertEqual(call.kwargs["json"]["job_title_or"], ["Senior Risk Analyst"])

    def test_residency_constraints(self):
        for outcome, texts in {
            "mismatch": ["California residency required.", "Only open to residents of California.",
                         "Texas residents are not eligible.", "Applicants must be legal residents of California.",
                         "Candidates must currently reside in CA.", "US remote, excluding Texas and Florida.",
                         "Applicants must reside in California, Nevada or Oregon.",
                         "This position is not available to applicants located in Texas."],
            "confirmed": ["Remote within the United States.", "Applicants must reside in California, Texas or Oregon.",
                          "Company headquarters are in California. Employees may work remotely anywhere in the US.",
                          "Texas residents are encouraged to apply.", "Remote role with quarterly travel to California.",
                          "This role is remote except in California."],
            "partial": ["Remote role. Applicants must be within commuting distance of the New York office."]
        }.items():
            for phrase in texts:
                with self.subTest(phrase=phrase):
                    actual = geography(dict(location="Texas", country_code="us"), dict(location="Texas", work_mode="Remote"),
                                       HiringRequest(work_mode="Remote"), phrase)
                    self.assertEqual(actual[0], outcome)
