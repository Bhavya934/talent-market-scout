import unittest

from pydantic import ValidationError

from agent.models import JobPosting, SalaryInformation, SearchAttempt, SearchPlan


PLAN = dict(title_variants=[" Analyst ", "analyst"], location="Bangalore",
            country_code="in", start_date="2026-11-12", end_date="2026-12-12",
            target_count=250)
JOB = dict(posting_id="adzuna:1", provider="Adzuna", title="Analyst")


class CollectionTests(unittest.TestCase):
    def test_plan(self):
        self.assertEqual(SearchPlan(**PLAN).title_variants, ["Analyst"])
        for change in [dict(title_variants=[]), dict(title_variants=[" "]),
                       dict(start_date="2026-12-13"), dict(target_count=0),
                       dict(target_count=True), dict(country_code="india")]:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                SearchPlan(**(PLAN | change))

    def test_search_outcomes(self):
        for status, count, error in [("success", 2, None), ("partial", 1, "timeout"),
                                     ("empty", 0, None), ("failed", 0, "rate limit")]:
            result = SearchAttempt(plan=PLAN, provider="Adzuna", status=status,
                                   retrieved_count=count, error=error)
            self.assertEqual(SearchAttempt.model_validate(result.model_dump(mode="json")), result)

    def test_inconsistent_outcomes(self):
        for status, count, error in [("failed", 0, None), ("success", 0, None),
                                     ("empty", 1, None), ("partial", 0, "timeout"),
                                     ("empty", -1, None), ("empty", 0, "timeout")]:
            with self.subTest(status=status, count=count), self.assertRaises(ValidationError):
                SearchAttempt(plan=PLAN, provider="Adzuna", status=status,
                              retrieved_count=count, error=error)

    def test_missing_and_partial_pay(self):
        self.assertIsNone(JobPosting(**JOB).salary)
        self.assertEqual(SalaryInformation(minimum=100).source, "unknown")
        self.assertIsNone(SalaryInformation(maximum=200).minimum)

    def test_invalid_pay(self):
        for data in [{}, dict(minimum=2, maximum=1), dict(minimum=-1), dict(maximum=0),
                     dict(minimum=float("inf")), dict(minimum=float("nan")),
                     dict(minimum=1, currency="rupees")]:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                SalaryInformation(**data)

    def test_posting_round_trip(self):
        job = JobPosting(**JOB, posted_date="2026-12-01", source_url="https://example.org/1",
                         salary=dict(minimum=100, maximum=100, period="hour",
                                     currency="INR", source="predicted"))
        self.assertEqual(JobPosting.model_validate(job.model_dump(mode="json")), job)
        with self.assertRaises(ValidationError):
            JobPosting(**JOB, source_url="invalid")
