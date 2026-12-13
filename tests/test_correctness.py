"""Offline reproductions of the independent review."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent.geography import geography
from agent.graph import build_graph
from agent.models import ClarificationDecision, HiringRequest, SearchPlan
from agent.nodes import Workflow
from agent.skills import mention
from agent.tools import fetch
from run_cli import run
from test_market_reliability import ad, brief
from test_retrieval import Model, execute, request
from test_workflow import response, row


class Correctness(unittest.TestCase):
    def test_undisclosed_band(self):
        b = brief([ad(i, i * 10000, salary_string_raw="Salary not disclosed") for i in range(5, 10)])
        self.assertIsNone(b.recommendations.salary_band)
        self.assertEqual(b.statistics.compensation.disclosure_percentage, 0)

    def test_pay_context(self):
        invalid = ["Compensation is not provided.", "Salary information unavailable.",
                   "Pay range not specified.", "Salary negotiable.", "Competitive salary.",
                   "25 days of paid leave.", "5 years of experience required.",
                   "Company employs 10,000 people.", "Salary not disclosed. Annual revenue $100,000.",
                   "Predicted salary $100,000", "Estimated $100,000", "Not disclosed. $100,000"]
        jobs = [ad(i, 100000, salary_string_raw=s) for i, s in enumerate(invalid)]
        jobs.extend(ad(i, i * 1000) for i in range(50, 55))
        p = brief(jobs).statistics.compensation
        self.assertEqual((p.disclosed_count, p.predicted_count, p.sample_size), (5, 2, 5))
        self.assertEqual((p.p25, p.median, p.p75), (51000, 52000, 53000))

    def test_pay_disclosed(self):
        for raw, lo, hi, period in [
            ("Base salary $80,000–$110,000 per year plus bonus and benefits", 80000, 110000, "year"),
            ("Salary was not disclosed in the previous listing. The current range is $80,000–$95,000.",
             80000, 95000, "year"), ("$45–$60 per hour", 45, 60, "hour"),
            ("Base salary $80,000 plus $5,000 bonus. Benefits not disclosed.", 80000, 80000, "year"),
            ("Annual range", 80000, 95000, "year")]:
            j = ad(1, lo, period, max_salary=hi, salary_string_raw=raw)
            p = brief([j]).statistics.compensation
            self.assertEqual((p.individual_observation, p.period), ((lo + hi) / 2, period))
            self.assertEqual(j.salary_evidence["salary_string_raw"], raw)

    def test_negation_graph(self):
        job = row(1) | dict(job_title="Analyst", description="We do not require Python")
        b, _, _ = execute(request("Analyst", "Texas", "us", required_skills=["Python"]),
                          [response(job), response(), response()])
        self.assertFalse(b.sources)

    def test_negations(self):
        for skill, phrase in [
            ("Python", "Python is not required"), ("Python", "No Python experience required"),
            ("Python", "Without prior Python knowledge"), ("Java", "Java knowledge is unnecessary"),
            ("Kubernetes", "We do not use K8s"), ("AWS", "AWS experience is not needed"),
            ("SQL", "Candidates do not need SQL experience"),
            ("React", "No prior React experience is necessary"),
            ("SQL", "No prior experience with SQL needed"), ("Python", "Python or Java is not required"),
            ("Java", "Python is required, but Java is not."), ("AWS", "No AWS experience required. Strong SQL skills are essential."),
            ("Java", "Java is not required, but JavaScript is."), ("Kubernetes", "We use Docker instead of Kubernetes."),
            ("Python", "No experience required. Training in Python provided."),
            ("Java", "Experience migrating from Java to Python.")]:
            with self.subTest(phrase=phrase):
                self.assertIsNone(mention(skill, phrase))

    def test_optional_and_mixed(self):
        for skill, text in [("Python", "Python is preferred but not mandatory."),
                            ("AWS", "AWS experience is a plus."), ("Docker", "Knowledge of Docker would be beneficial."),
                            ("Java", "Java is optional."), ("Kubernetes", "K8s experience is desirable."),
                            ("SQL", "No prior SQL experience is required, but it is considered an advantage."),
                            ("Python", "Experience with either Python or Java is acceptable.")]:
            with self.subTest(text=text):
                self.assertTrue(mention(skill, text))
                self.assertFalse(mention(skill, text, required=True))
        for skill, text in [("Python", "Python is required, but Java is not."),
                            ("SQL", "No AWS experience required. Strong SQL skills are essential."),
                            ("JavaScript", "Java is not required, but JavaScript is."),
                            ("Docker", "We use Docker instead of Kubernetes."),
                            ("React", "React experience is required. React Native is not required."),
                            ("Python", "Not only Python but also SQL."), ("Python", "Python is not the only language we use."),
                            ("Python", "Experience migrating from Java to Python.")]:
            self.assertTrue(mention(skill, text), text)

    def update_request(self, previous, answer, **fields):
        w = Workflow(Mock(), "fake", 1, 1)
        req = request("Backend developer", "Austin", "us", city="Austin") | fields
        w.generate = Mock(return_value=ClarificationDecision(request=req, needs_clarification=False, questions=[]))
        history = previous.get("clarifications", []) + [dict(questions=["Which city?"], answer=answer)]
        return w.understand(previous | dict(original_request="Senior Python backend developer in Texas with AWS",
                                            clarifications=history)) | {"clarifications": history}

    def test_null_update(self):
        for changes in [dict(required_skills=None), dict(required_skills=[]), {}, dict(required_skills=["Python"])]:
            old = dict(required_skills=["Python", "AWS"], seniority="Senior", minimum_years=5,
                       location="Texas", region="Texas", country_code="us")
            new = self.update_request(old, "Austin.", seniority=None, minimum_years=None, **changes)
            self.assertEqual((new["required_skills"], new["seniority"], new["minimum_years"],
                              new["city"], new["region"]), (["Python", "AWS"], "Senior", 5, "Austin", "Texas"))

    def test_corrections(self):
        old = dict(required_skills=["Python", "AWS", "Docker"], seniority="Senior", region="Texas")
        a = self.update_request(old, "Actually, Java instead of Python. Remove the AWS requirement.",
                                required_skills=["Java"])
        self.assertEqual(set(a["required_skills"]), {"Java", "Docker"})
        b = self.update_request(a, "Make Docker optional. Add PostgreSQL as a mandatory skill. Any seniority is fine.",
                                required_skills=["PostgreSQL"], preferred_skills=["Docker"])
        self.assertEqual(set(b["required_skills"]), {"Java", "PostgreSQL"})
        self.assertEqual(b["preferred_skills"], ["Docker"])
        self.assertIsNone(b["seniority"])
        c = self.update_request(a, "Change the location from Austin to Dallas. Keep everything else the same.",
                                location="Dallas", city="Dallas")
        self.assertEqual((c["city"], c["region"], c["required_skills"]), ("Dallas", "Texas", a["required_skills"]))

    def test_residency_graph(self):
        job = row(7) | dict(remote=True, description="Candidates must be based in California. Remote position.")
        b, _, _ = execute(request("Software Engineer", "Texas", "us", work_mode="Remote"),
                          [response(job), response(), response()])
        self.assertFalse(b.sources)

    def test_residency(self):
        for status, phrases in {
            "confirmed": ["Remote anywhere in the United States.", "Remote position available to Texas residents only.",
                          "Company headquartered in California. This position is fully remote across the United States.",
                          "Remote position available in Texas, Florida and New York.", "Must reside in TX or FL.",
                          "Remote across the US. Occasional travel to California."],
            "mismatch": ["Remote position. Applicants must reside in California.", "Remote nationwide except Texas.",
                         "Remote role. Must be based in Canada.", "Candidates must be residents of California, Oregon or Washington.",
                         "Must be based in CA or NY.", "Remote nationwide excluding TX."],
            "partial": ["Candidates must live within commuting distance of San Francisco.",
                        "Remote position. Location restrictions unspecified."]}.items():
            for phrase in phrases:
                with self.subTest(phrase=phrase):
                    result = geography(dict(country_code="us", location="Texas"),
                                       dict(location="Remote", work_mode="Remote", country_codes=["us"]),
                                       HiringRequest(work_mode="Remote"), phrase)
                    self.assertEqual(result[0], status)

    def test_title_wire(self):
        b, bodies, _ = execute(request("Engineer, Backend", "Texas", "us"), [response()] * 3)
        self.assertEqual(bodies[0]["job_title_or"], ["Engineer Backend"])
        self.assertEqual(b.run_notes.search_attempts[0].plan.title_variants, bodies[0]["job_title_or"])

    def test_title_variants(self):
        titles = ["Software Engineer, Backend", "Engineer, Data Platform", "Senior Developer, Python",
                  "VP, Engineering", "Sales and Marketing Manager", "C++ Developer", ".NET Engineer",
                  "Research & Development Engineer"]
        base = dict(location="TX", country_code="us", start_date="2026-01-01", end_date="2026-01-31", target_count=5)
        plan = SearchPlan(**base, title_variants=titles + ["VP Engineering"], description_terms=["Data, Analytics"])
        self.assertEqual(plan.title_variants, [t.replace(",", "") for t in titles])
        self.assertEqual(plan.description_terms, ["Data Analytics"])
        with self.assertRaises(ValueError):
            SearchPlan(**base, title_variants=[", ,"])

    def test_threshold(self):
        for n, category in [(19, "Competitive"), (20, "Hard to fill")]:
            b = brief([ad(i) for i in range(n)])
            self.assertEqual(b.hiring_outlook.category, category)
            self.assertIn("borderline", " ".join(b.run_notes.limitations).lower())

    def test_pay_conflicts(self):
        jobs = [ad(1, 500000, salary_string_raw="$90,000 per year"),
                ad(2, 55, salary_string_raw="$55 per hour"),
                ad(3, 85000, salary_string_raw="85000 EUR")]
        p = brief(jobs).statistics.compensation
        self.assertEqual((p.disclosed_count, p.sample_size), (3, 0))
        self.assertEqual(len(p.exclusions["Source amount or units conflict with parsed pay"]), 3)

    def test_resume_approval_expansion(self):
        req = request("Backend developer", "Texas", "us", region="Texas", seniority="Senior",
                      minimum_years=5, required_skills=["Python", "AWS"])

        class Clarifying(Model):
            def with_structured_output(self, schema, method):
                if schema != ClarificationDecision:
                    return super().with_structured_output(schema, method)

                def invoke(prompt):
                    first = not json.loads(prompt.split("Input data:")[1])["answers"]
                    update = request(req["role"], "Austin", "us", city="Austin", required_skills=None)
                    return dict(request=req if first else update, needs_clarification=first,
                                questions=["Which city?"] if first else [])
                return SimpleNamespace(invoke=invoke)

        job = row(1) | dict(job_title="Senior Backend Developer", location="Austin, TX",
                            description="5 years of experience. AWS and Python required.")
        post = Mock(side_effect=[response(status=500), response(),
                                 response(job | dict(id=2, description="5 years of experience. AWS only.")),
                                 response(job)])
        answers = iter(["Austin.", json.dumps(dict(title_variants=["Senior, Backend Developer"])), "", ""])
        query = "Senior Python backend developer in Texas with at least five years of experience and AWS."
        with patch("agent.tools.fetch", side_effect=lambda *a: fetch(*a, post=post)), \
                patch("agent.tools.time.sleep"), patch("builtins.print"):
            b = run(build_graph(Workflow(Clarifying(req), "fake", 1, 5)), query, lambda _: next(answers), review=True)
        self.assertEqual(b.run_notes.original_request, query)
        self.assertEqual((b.request.region, b.request.city, b.request.minimum_years), ("Texas", "Austin", 5))
        self.assertEqual(b.request.required_skills, ["Python", "AWS"])
        self.assertEqual([s.posting_id for s in b.sources], ["theirstack:1"])
        self.assertEqual(post.call_count, 4)
        for call in post.call_args_list:
            self.assertEqual(call.kwargs["json"]["job_title_or"], ["Senior Backend Developer"])
        self.assertNotIn("job_description_contains_or", post.call_args.kwargs["json"])

    def test_explicit_clearing_and_change(self):
        updated = self.update_request(dict(work_mode="Remote", currency="USD", seniority="Senior"),
                                      "Any work mode. Any currency. Change to Junior.", seniority="Junior")
        self.assertEqual(updated["cleared_defaults"], ["currency", "work_mode"])
        self.assertEqual((updated["currency"], updated["work_mode"], updated["seniority"]), (None, None, "Junior"))

    def test_work_mode_alternatives(self):
        updated = self.update_request(dict(work_mode="Hybrid"), "Remote is also acceptable.")
        self.assertIsNone(updated["work_mode"])
        req = request("Software Engineer", "Texas", "us", allowed_modes=updated["allowed_modes"])
        jobs = [row(1) | dict(remote=True), row(2) | dict(hybrid=True),
                row(3) | dict(remote=False, hybrid=False)]
        b, _, _ = execute(req, [response(*jobs), response(), response()], target=3)
        self.assertEqual([s.posting_id for s in b.sources], ["theirstack:1", "theirstack:2"])

    def test_remote_office_and_conflict(self):
        req = HiringRequest(work_mode="Remote")
        plan = dict(location="Florida", country_code="us")
        job = dict(location="California", work_mode="Remote")
        self.assertEqual(geography(plan, job, req, "Remote across the United States.")[0], "confirmed")
        self.assertEqual(geography(plan, job, req, "Remote in CA, NY or FL.")[0], "confirmed")
        self.assertEqual(geography(plan, job, req, "Applicants must live in CA, US.")[0], "mismatch")
        self.assertEqual(geography(plan, dict(location="Florida"), req, "Must live in Miami.")[0], "partial")
        job.update(locations=[dict(label="Florida", country_code="us")])
        self.assertEqual(geography(plan, job, req, "Remote across the US.")[0], "partial")

    def test_four_week_boundary(self):
        jobs = [ad(i, date_posted="2026-11-15") for i in range(10)]
        self.assertEqual(brief(jobs).hiring_outlook.category, "Favourable")
        self.assertEqual(brief(jobs, partial=True).hiring_outlook.category, "Competitive")
        self.assertIsNone(brief(jobs, start="2026-11-16").hiring_outlook)
        shorter = [ad(i, date_posted="2026-11-16") for i in range(10)]
        self.assertEqual(brief(shorter, start="2026-11-16").hiring_outlook.category, "Competitive")
        jobs[-1] = ad(11, date_posted="2026-11-14")
        self.assertIn("Tentative", brief(jobs).hiring_outlook.reason)

    def test_window(self):
        jobs = [ad(i) for i in range(19)]
        for day, expected in [("2026-12-06", "Hard to fill"), ("2026-12-05", "Competitive"),
                              (None, "Competitive")]:
            b = brief(jobs + [ad(20, date_posted=day)])
            self.assertEqual(b.hiring_outlook.category, expected)
        for firms in (9, 10):
            b = brief([ad(i, company=f"Firm {i % firms}") for i in range(20)])
            self.assertEqual(b.hiring_outlook.category, "Competitive" if firms == 9 else "Hard to fill")
