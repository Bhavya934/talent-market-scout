import unittest

from pydantic import ValidationError

from agent.models import MarketBrief


def example():
    evidence = dict(name="SQL", count=1, percentage=50, posting_ids=["a"])
    pay = dict(currency="INR", period="year", sample_size=2, supporting_posting_ids=["a", "b"],
               disclosed_count=2, predicted_count=0, disclosure_percentage=100,
               p25=800000, median=900000, p75=1000000)
    stats = dict(retrieved_count=2, unique_count=2, duplicates_removed=0, relevant_count=2,
                 analyzed_posting_ids=["a", "b"], recency_days=30, recent_count=0,
                 known_posting_dates=0, usable_descriptions=2, skills=[evidence],
                 top_employers=[], compensation=pay)
    request = dict(role="Analyst", location="Bangalore")
    plan = dict(title_variants=["Analyst"], location="Bangalore", country_code="in",
                start_date="2026-11-12", end_date="2026-12-12", target_count=2)
    attempt = dict(plan=plan, provider="Example", status="success", retrieved_count=2)
    notes = dict(original_request="Analyst", search_attempts=[attempt], search_expansions=0,
                 clarifications=[dict(questions=["Where?"], answer="Bangalore")],
                 postings_analyzed=2, duplicates_removed=0, assumptions=[], warnings=[],
                 limitations=["Small sample."])
    return dict(
        summary=["Two postings were analyzed.", "One mentioned SQL."],
        status="completed", request=request, statistics=stats, run_notes=notes,
        sources=[dict(posting_id=i, title="Analyst", provider="Example") for i in "ab"],
        insights=[dict(finding="One ad mentions SQL.", confidence="Low",
                       supporting_count=1, evidence_ids=["a"])],
        recommendations=dict(suggested_title="Analyst", priority_skills=["SQL"],
                             salary_band=dict(minimum=800000, maximum=1000000,
                                              currency="INR", period="year"),
                             limitations=[], evidence_ids=["a", "b"]),
        hiring_outlook=dict(category="Competitive", reason="Two similar openings.",
                            evidence_ids=["a", "b"]),
    )


class ReportTests(unittest.TestCase):
    def test_export_round_trip(self):
        brief = MarketBrief.model_validate(example())
        self.assertEqual(MarketBrief.model_validate_json(brief.model_dump_json()), brief)

    def test_invalid_reports(self):
        for path, value in [
            (("summary",), ["Only one sentence."]),
            (("sources", 1, "posting_id"), "a"),
            (("insights", 0, "confidence"), "High"),
            (("insights", 0, "supporting_count"), 2),
            (("insights", 0, "evidence_ids"), ["unknown"]),
            (("recommendations", "priority_skills"), ["Python"]),
            (("recommendations", "salary_band", "maximum"), 2000000),
            (("recommendations", "salary_band"), None),
            (("run_notes", "search_expansions"), 3),
            (("run_notes", "postings_analyzed"), 3),
            (("hiring_outlook", "category"), "Easy"),
            (("hiring_outlook", "reason"), "One\nTwo"),
            (("hiring_outlook",), None),
        ]:
            data = example()
            target = data
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(ValidationError):
                MarketBrief.model_validate(data)

    def test_failed_search(self):
        data = example()
        data.update(status="insufficient_evidence", sources=[], insights=[], hiring_outlook=None,
                    summary=["Search timed out.", "Demand is unknown."])
        data["statistics"].update(retrieved_count=0, unique_count=0, relevant_count=0,
                                  analyzed_posting_ids=[], usable_descriptions=0, skills=[],
                                  compensation=dict(sample_size=0, supporting_posting_ids=[],
                                                    disclosed_count=0, predicted_count=0,
                                                    disclosure_percentage=None))
        data["run_notes"].update(postings_analyzed=0, limitations=["Search timed out."])
        data["run_notes"]["search_attempts"][0].update(status="failed", retrieved_count=0,
                                                       error="Timeout")
        data["recommendations"].update(suggested_title=None, salary_band=None, priority_skills=[],
                                       evidence_ids=[], limitations=["No evidence."])
        self.assertIsNone(MarketBrief.model_validate(data).hiring_outlook)
        data["run_notes"]["limitations"] = []
        with self.assertRaises(ValidationError):
            MarketBrief.model_validate(data)
