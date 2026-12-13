"""Offline report regressions with synthetic provider records and structured answers."""
import unittest

from pydantic import ValidationError

from agent.models import EvidenceCount, HiringRequest, MarketBrief, PostingEvidence
from agent.report import skill_advice
from agent.formatting import money
from run_cli import markdown
from run_web import result
from test_market_reliability import ad, brief
from test_retrieval import execute, request
from test_workflow import response, row


class ClientReports(unittest.TestCase):
    def test_reject_changed_claims(self):
        b = brief([ad(i, i*100) for i in range(1, 7)])
        for path, replacement in [
            (("summary", 0), "There are 90 openings."),
            (("coverage", "distinct_employers"), 20),
            (("recommendations", "title_reason"), "This appeared in 70 ads."),
            (("statistics", "compensation", "median"), 325),
            (("sources", 0, "skill_mentions"), ["Python"]),
            (("insights", 0, "confidence_reason"), "Guaranteed."),
            (("insights", 0, "evidence_ids", 0), "theirstack:2"),
            (("sources", 0, "posting_id"), "other"),
            (("sources", 0, "salary_evidence", "max_salary"), 500),
            (("sources", 0, "source_url"), "https://example.org/unrelated"),
            (("hiring_outlook", "category"), "Favourable"),
        ]:
            with self.subTest(path=path), self.assertRaises(ValidationError):
                data = b.model_dump(mode="json")
                part = data
                for k in path[:-1]:
                    part = part[k]
                part[path[-1]] = replacement
                MarketBrief(**data)

    def test_aliases_preserve_mentions_and_count_once(self):
        phrases = ["Microsoft Excel", "excel", "Go", "Golang", "React JS", "React.js"]
        record = PostingEvidence(posting_id="a", is_relevant=True, skills=phrases,
                                 evidence_snippets=phrases)
        self.assertEqual(record.skills, ["Excel", "Go", "React"])
        self.assertEqual(record.evidence_snippets, phrases)

    def test_tied_skills(self):
        req = request("Software Engineer", "Texas", "us", required_skills=["Java", "Python"])
        jobs = [row(i) | dict(description="Java and Python") for i in (1, 2)]
        b, _, _ = execute(req, [response(*jobs)], target=2)
        self.assertIn("Java and Python each", b.summary[1])
        self.assertIn("screened", b.recommendations.skill_action)
        unrestricted = b.request.model_copy(update={"required_skills": None})
        self.assertIn("before requiring both", skill_advice(unrestricted, b.statistics.skills)[1])

    def test_thin_pay_coverage(self):
        b = brief([ad(i, 90000 if i < 5 else None) for i in range(11)])
        self.assertIn("$90,000", b.summary[2])
        self.assertIsNone(b.recommendations.salary_band)
        self.assertIn("5 of 11", b.recommendations.pay_action)

    def test_no_arbitrary_priority_at_cutoff(self):
        rows = [EvidenceCount(name=name, posting_ids=list("abcd"[:n]), count=n, percentage=n*25)
                for name, n in [("SQL", 4), ("Excel", 3), ("Python", 2), ("R", 2)]]
        priority, _ = skill_advice(HiringRequest(role="Analyst", location="Texas"), rows)
        self.assertEqual(priority, ["SQL", "Excel"])

    def test_salary_views(self):
        self.assertEqual(money(800000, "INR"), "₹8,00,000")
        for jobs, expected in [
            ([], []), ([ad(1)], []), ([ad(1, 30, "hour")], ["$30 per hour"]),
            ([ad(1, 100), ad(2, 200)], ["$125 per year", "$150 per year", "$175 per year"]),
            ([ad(i, i*100) for i in range(1, 6)], ["$200 per year", "$300 per year", "$400 per year"])]:
            b = brief(jobs)
            data = result(b)
            self.assertEqual(data["brief"], b.model_dump(mode="json"))
            self.assertEqual(data["markdown"], markdown(b))
            self.assertEqual([v for _, v in data["display"]["amounts"]], expected)
            for amount in expected:
                self.assertIn(amount, data["markdown"])
            self.assertEqual(bool(b.recommendations.salary_band), len(jobs) == 5)
            self.assertTrue(2 <= len(b.summary) <= 3)

    def test_incompatible_and_unknown_pay(self):
        b = brief([ad(1, 50, "hour"), ad(2, 100), ad(3, 120), ad(4, 5, currency="EUR"),
                   ad(5, 20, None), ad(6, 55, salary_string_raw="Estimated $55")])
        p = b.statistics.compensation
        self.assertEqual((p.disclosed_count, p.sample_size, p.predicted_count), (5, 2, 1))
        self.assertEqual(p.exclusions["Missing units"], ["theirstack:5"])
        self.assertEqual(b.insights[-1].confidence, "Low")
        self.assertIn("Other currency or period", markdown(b))

    def test_partial_analysis_and_skills(self):
        req = request("Software Engineer", "Texas", "us", required_skills=["Python"],
                      preferred_skills=["AWS"])
        ads = [row(1), row(2) | dict(description="Python and AWS"),
               row(3) | dict(description="Java"), row(4) | dict(location="California")]
        b, _, _ = execute(req, [response(*ads), response(), response()], target=4)
        c = b.coverage
        self.assertEqual((c.analyzed, c.partial_matches, c.rejected, c.omitted), (4, 1, 1, 0))
        self.assertEqual(b.statistics.relevant_count, 2)
        self.assertEqual([(x.name, x.percentage) for x in b.statistics.skills], [("Python", 100), ("AWS", 50)])
        self.assertEqual(b.recommendations.priority_skills, ["Python"])
        self.assertIn("optional", b.recommendations.skill_action)
        self.assertIn("screened", b.recommendations.skill_action)

    def test_unfamiliar_roles(self):
        cases = [
            ("Backend Engineer", "Hyderabad", "in", "Python, FastAPI, AWS", {"seniority": "Senior"}),
            ("Registered Nurse", "New York City", "us", "Patient care", {}),
            ("Civil Engineer", "Austin, Texas", "us", "AutoCAD", {}),
            ("Financial Analyst", "London", "gb", "Financial modelling", {}),
            ("Mechanical Design Engineer", "Germany", "de", "CAD", {}),
            ("Machine Learning Engineer", "India", "in", "PyTorch", {"work_mode": "Remote"}),
            ("Java Developer", "Pune", "in", "Java", {"seniority": "Senior"}),
            ("Digital Marketing Specialist", "Mumbai", "in", "SEO", {}),
            ("Product Manager", "San Francisco", "us", "Product discovery", {}),
            ("Embedded Systems Engineer", "Texas", "us", "Firmware", {})]
        for role, place, code, skills, options in cases:
            with self.subTest(role=role):
                req = request(role, place, code, required_skills=skills.split(", "), **options)
                title = (options.get("seniority", "")+" "+role).strip()
                description = "Experience with "+skills
                ad_data = dict(id=1, job_title=title, company="Example", location=place,
                               description=description, country_code=code, remote=bool(options.get("work_mode")))
                query = f"{options.get('work_mode', '')} {title} in {place} requiring {skills}".strip()
                vague = role.startswith("Embedded")
                b, bodies, _ = execute(req, [response(ad_data)], "Engineer in Texas" if vague else query,
                                       ["Embedded systems engineering in Texas requiring firmware"])
                self.assertEqual(bool(b.run_notes.clarifications), vague)
                self.assertEqual(bodies[0]["job_country_code_or"], [code.upper()])
                self.assertIn(role, b.summary[0])
                self.assertIn(place, b.summary[0])
                self.assertEqual(b.recommendations.suggested_title, title)
                self.assertEqual(set(b.recommendations.priority_skills), set(req["required_skills"]))
                self.assertIsNone(b.recommendations.salary_band)
                self.assertTrue(all(i.evidence_ids == ["theirstack:1"] for i in b.insights))
