"""Offline graph tests. Model responses are fixtures, not live quality measurements."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent.graph import build_graph
from agent.models import ClarificationDecision, SearchPlan
from agent.duplicates import deduplicate
from agent.matching import matches_location
from agent.nodes import Workflow, ExtractionBatch, ground
from agent.skills import mention
from agent.tools import fetch
from run_cli import run, markdown
from test_workflow import response, row


class Model:
    def __init__(self, req):
        self.req = req
        self.calls = []

    def with_structured_output(self, schema, method):
        def invoke(prompt):
            data = json.loads(prompt.split("Input data:")[1])
            self.calls.append((schema, data))
            if schema == ClarificationDecision:
                vague = data["original"] == "Engineer in Texas" and not data["answers"]
                return dict(request=dict(location="Texas") if vague else self.req,
                            needs_clarification=vague, questions=["Which role and city?"] if vague else [])
            if schema == SearchPlan:
                return dict(title_variants=[self.req["role"]], location="Wrong city", country_code="xx",
                            start_date=data["start_date"], end_date=data["end_date"], target_count=1)
            return dict(postings=[dict(posting_id=k, is_relevant=True,
                                      skills=self.req.get("required_skills", [])) for k in data["ads"]])
        return SimpleNamespace(invoke=invoke)

    def bind_tools(self, tools, tool_choice):
        def invoke(prompt):
            titles = json.loads(prompt.split("Input data:")[1])["title_variants"]
            return SimpleNamespace(tool_calls=[dict(name=tool_choice, args=dict(titles=titles[:1]))])
        return SimpleNamespace(invoke=invoke)


def execute(req, pages, query=None, answers=(), review=False, target=1):
    model = Model(req)
    post = Mock(side_effect=pages)
    replies = iter(answers)
    with patch("agent.tools.fetch", side_effect=lambda *a: fetch(*a, post=post)), patch("builtins.print"):
        brief = run(build_graph(Workflow(model, "fake", target, 10)), query or req["role"],
                    lambda _: next(replies), review=review)
    return brief, [c.kwargs["json"] for c in post.call_args_list], model.calls


def request(role, location, code, **fields):
    return dict(role=role, location=location, country_code=code, **fields)


class RetrievalTests(unittest.TestCase):
    def test_ten_requests(self):
        cases = [
            (request("Backend Engineer", "Hyderabad", "in", seniority="Senior", city="Hyderabad",
                     region="Telangana", required_skills=["Python", "FastAPI"], preferred_skills=["AWS"],
                     work_mode="Hybrid", minimum_years=5), "Hyderabad, Telangana, India"),
            (request("Data Analyst", "Bangalore", "in", seniority="Junior",
                     required_skills=["SQL", "Power BI"]), "Bengaluru"),
            (request("Machine Learning Engineer", "India", "in", country="India", work_mode="Remote"), "Pune"),
            (request("Civil Engineer", "Austin, Texas", "us", city="Austin", region="Texas"), "Austin, TX"),
            (request("Registered Nurse", "New York City", "us"), "NYC"),
            (request("Java Developer", "Pune", "in", seniority="Senior", required_skills=["Spring Boot"]), "Pune"),
            (request("Frontend Developer", "Gurgaon", "in", required_skills=["React", "TypeScript"]), "Gurugram"),
            (request("Mechanical Design Engineer", "Germany", "de", country="Germany"), "Berlin"),
            (request("Cybersecurity Analyst", "London", "gb", minimum_years=3), "London, UK"),
            (request("Embedded Systems Engineer", "Dallas", "us", city="Dallas", region="Texas"), "Dallas, TX")]
        for req, location in cases:
            with self.subTest(role=req["role"]):
                title = (req.get("seniority", "") + " " + req["role"]).strip()
                description = "Skills " + ", ".join(req.get("required_skills", []))
                if "minimum_years" in req:
                    description += f" with {req['minimum_years']} years of experience"
                ad = row(1) | dict(job_title=title, location=location, description=description,
                                   country_code=req["country_code"], remote=req.get("work_mode") == "Remote",
                                   hybrid=req.get("work_mode") == "Hybrid")
                query = f"{req.get('work_mode', '')} {title} in {req['location']} {description}".strip()
                if req.get("preferred_skills"):
                    query += " preferably AWS"
                if req["location"] == "Dallas":
                    query = "Engineer in Texas"
                b, bodies, calls = execute(req, [response(ad)], query, ["Embedded systems engineer in Dallas"])
                self.assertEqual(b.run_notes.original_request, query)
                self.assertEqual(b.statistics.relevant_count, 1)
                self.assertEqual(bodies[0]["job_country_code_or"], [req["country_code"].upper()])
                self.assertEqual(bodies[0]["job_title_or"], [req["role"]])
                for schema, data in calls:
                    if schema in (SearchPlan, ExtractionBatch):
                        for k, v in req.items():
                            self.assertEqual(data["request"][k], v)
                            self.assertEqual(getattr(b.request, k), v)
                if req.get("preferred_skills"):
                    self.assertNotIn("AWS", bodies[0]["job_description_contains_or"])
                    self.assertIn("FastAPI", markdown(b))
                if req["location"] == "Dallas":
                    self.assertIn("Dallas", b.run_notes.clarifications[0].answer)

    def test_rejected_ads_never_contribute(self):
        req = request("Software Engineer", "Texas", "us", required_skills=["Python"],
                      work_mode="Remote", exclusions=["internship"], employment_type="Full-time")
        base = dict(remote=True, employment_statuses=["full_time"])
        changes = [{}, {"location": None}, {"location": "Oakland, CA"}, {"description": "No Python required"},
                   {"job_title": "Software Engineer Internship"}, {"hybrid": True},
                   {"job_title": "Software Engineer Recruiter"}, {"country_code": "ca"},
                   {"description": "Python Canada only"}, {"employment_statuses": ["part_time"]}]
        ads = [row(i) | base | x for i, x in enumerate(changes, 1)]
        b, bodies, _ = execute(req, [response(*ads)], target=10)
        self.assertEqual([x.status for x in b.run_notes.assessments],
                         ["confirmed", "partial", "mismatch", "partial"] + ["mismatch"] * 6)
        self.assertEqual(b.statistics.compensation.individual_observation, 15000)
        self.assertEqual(b.statistics.skills[0].count, 1)
        self.assertEqual(bodies[0]["workplace_types_or"], ["remote"])
        self.assertEqual(bodies[0]["employment_statuses_or"], ["full_time"])

    def test_approval_and_expansion(self):
        req = request("Engineer", "Texas", "us", required_skills=["Python"])
        edits = dict(title_variants=["Backend Engineer", "API Engineer"], location="Pune",
                     country_code="in", work_mode="Hybrid", currency="INR", start_date="2025-01-01")
        ad = row(1) | dict(hybrid=True, location="Pune")
        b, bodies, _ = execute(req, [response(ad), response(ad), response(ad | dict(
            id=2, job_title="API Engineer"))], answers=[json.dumps(edits), "", ""], review=True)
        self.assertEqual(b.run_notes.search_expansions, 2)
        self.assertEqual(b.request.currency, "INR")
        self.assertEqual(b.statistics.duplicates_removed, 1)
        self.assertEqual(b.statistics.relevant_count, 1)
        self.assertEqual(b.sources[0].title, "API Engineer")
        self.assertTrue(b.run_notes.assessments[0].duplicates)
        for body in bodies:
            self.assertEqual(body["job_title_or"], edits["title_variants"])
            self.assertEqual(body["posted_at_gte"], edits["start_date"])
            self.assertEqual(body["job_country_code_or"], ["IN"])
            self.assertEqual(body["workplace_types_or"], ["hybrid"])
        self.assertNotIn("job_description_contains_or", bodies[1])
        self.assertEqual(b.request.required_skills, ["Python"])

    def test_each_approved_search_keeps_its_scope(self):
        req = request("Engineer", "Texas", "us")
        first = row(1) | dict(job_title="Backend Engineer")
        second = row(2) | dict(job_title="API Engineer")
        answers = [json.dumps({"title_variants": [name]}) for name in ("Backend Engineer", "API Engineer")]
        b, _, _ = execute(req, [response(first), response(second)], answers=answers, review=True, target=2)
        self.assertEqual(b.statistics.relevant_count, 2)

    def test_experience_and_seniority(self):
        req = request("Software Engineer", "Texas", "us", minimum_years=5, seniority="Senior")
        jobs = [row(i) | dict(job_title=level+" Software Engineer", description=text)
                for i, (level, text) in enumerate([("Senior", "5+ years of experience"),
                    ("Junior", "5 years experience"), ("Senior", "2 years experience"),
                    ("Senior", "Python")], 1)]
        b, _, _ = execute(req, [response(*jobs), response(), response()], target=4)
        self.assertEqual([a.status for a in b.run_notes.assessments],
                         ["confirmed", "mismatch", "mismatch", "partial"])

    def test_location_is_not_a_skill(self):
        batch = ExtractionBatch(postings=[dict(posting_id="a", is_relevant=True, skills=["Java"])])
        ev = ground(batch, {"a": ("job", "Engineer\nJava, Indonesia\nPython")}, batched=True)
        self.assertEqual(ev.postings[0].skills, [])

    def test_structured_location_and_on_site(self):
        req = request("Software Engineer", "Austin", "us", region="Texas", city="Austin", work_mode="On-site")
        ad = row(1) | dict(location=None, remote=False, hybrid=False,
                           locations=[dict(city="Austin", state_code="TX", country_code="US")])
        b, bodies, _ = execute(req, [response(ad)])
        self.assertEqual(bodies[0]["workplace_types_or"], ["on_site"])
        self.assertEqual(b.sources[0].location, "Austin, TX")

    def test_reposted_copy(self):
        copy = " ".join("word" + str(i) for i in range(80))
        a = dict(posting_id="a", title="Engineer", company="Firm", description=copy, location="London")
        b = a | dict(posting_id="b", description=copy+" apply now")
        c = a | dict(posting_id="c", description=copy+" vacancy 999")
        self.assertEqual(deduplicate([a], [b, c])[1], 1)

    def test_geo(self):
        for q, place in [("SF", "San Francisco"), ("Austin, Texas", "Austin, TX"), ("NYC", "New York, NY")]:
            self.assertTrue(matches_location(q, "us", place))
        for q, place in [("Texas", "Texas City, CA"), ("NYC", "Buffalo, New York"),
                         ("Austin", "Austin, Canada"), ("London", None)]:
            self.assertFalse(matches_location(q, "us", place))

    def test_urls(self):
        jobs = [dict(posting_id=str(i), source_url=f"https://example.org/job?id={key}&utm_source={i}")
                for i, key in enumerate([1, 1, 2])]
        out, count = deduplicate([], jobs)
        self.assertEqual((len(out), count), (2, 1))
        self.assertEqual(out[0]["duplicates"][0]["source_url"], jobs[1]["source_url"])

    def test_cross_platform(self):
        job = dict(posting_id="A", company="Acme Inc.", title="Sr. Engineer", location="Pune",
                   description="Design bridges", source_url="https://a.test/1")
        other = job | dict(posting_id="B", company="Acme", title="Senior Engineer", source_url="https://b.test/2")
        out, count = deduplicate([job], [other, other | dict(posting_id="C", description="Build roads", source_url=None)])
        self.assertEqual((len(out), count), (2, 1))

    def test_skill_boundaries(self):
        for skill, text in [("Java", "JavaScript"), ("C", "C++ C#"), ("SQL", "MySQL"),
                            ("Go", "Go home"), ("React", "React Native"), ("R", "R&D"),
                            ("SQL", "SQL is not required"), ("AWS", "Without AWS"), ("Java", "Python")]:
            self.assertIsNone(mention(skill, text))
        for skill in ("C", "C++", "C#", "R", "Go"):
            self.assertEqual(mention(skill, "Programming skills: " + skill), skill)

    def test_grounded_aliases(self):
        for alias, name in [("Postgres", "PostgreSQL"), ("JS", "JavaScript"), ("TS", "TypeScript"),
                            ("Amazon Web Services", "AWS"), ("K8s", "Kubernetes"), ("React.js", "React"),
                            ("NodeJS", "Node.js"), ("ML", "Machine Learning"), ("AI", "Artificial Intelligence"),
                            ("Google Cloud Platform", "GCP")]:
            batch = ExtractionBatch(postings=[dict(posting_id="a", is_relevant=True,
                                                   skills=[alias, name, "invented"])])
            ev = ground(batch, {"a": ("job", "Skills: " + alias)}).postings[0]
            self.assertEqual(ev.skills, [name])
            self.assertEqual(ev.evidence_snippets, [alias])
