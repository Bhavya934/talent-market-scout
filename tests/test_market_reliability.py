"""Offline regressions through the real adapter, evidence merge and report."""
import unittest

from agent.compensation import compensation
from agent.models import MarketBrief, SalaryStatistics, SearchAttempt
from agent.report import report, statistics
from agent.tools import normalize
from run_cli import markdown


def ad(i, amount=None, period="year", currency="USD", **changes):
    data = dict(id=i, job_title="Analyst", location="Texas", company=f"Firm {i}",
                description="SQL", date_posted="2026-12-12")
    if amount is not None:
        data.update(min_salary=amount, max_salary=amount, salary_string_raw=f"{amount} {currency}",
                    salary_currency=currency, salary_period=period)
    return normalize(data | changes, [])


def brief(jobs, target=30, partial=False, start="2026-11-13"):
    plan = dict(location="Texas", country_code="us", start_date=start,
                end_date="2026-12-12", title_variants=["Analyst"], target_count=target)
    attempt = SearchAttempt(plan=plan, provider="TheirStack", retrieved_count=len(jobs),
                            status="partial" if partial else "success" if jobs else "empty",
                            error="Interrupted" if partial else None)
    evidence = [dict(posting_id=j.posting_id, is_relevant=True, skills=["SQL"],
                     evidence_snippets=["SQL"]) for j in jobs]
    state = dict(original_request="Analyst in Texas", role="Analyst", location="Texas",
                 as_of=plan["end_date"], search_plan=plan, duplicates_removed=0,
                 postings=[j.model_dump(mode="json") for j in jobs],
                 batch_results=[dict(postings=evidence)] if jobs else [],
                 search_history=[attempt.model_dump(mode="json")], search_expansions=0,
                 warnings=[], assumptions=[], clarifications=[])
    state.update(statistics(state))
    return MarketBrief(**report(state)["brief"])


class MarketReliability(unittest.TestCase):
    def test_target_invariance(self):
        jobs = [ad(i) for i in range(24)]
        a, b = brief(jobs, 24), brief(jobs, 30)
        self.assertEqual(a.hiring_outlook.category, "Hard to fill")
        self.assertEqual(a.hiring_outlook, b.hiring_outlook)
        self.assertEqual(a.insights, b.insights)

    def test_empty(self):
        b = brief([])
        self.assertIsNone(b.hiring_outlook)
        self.assertIsNone(b.statistics.compensation.disclosure_percentage)
        self.assertEqual(b.status, "insufficient_evidence")

    def test_one_ad(self):
        b = brief([ad(1)])
        self.assertIn("Tentative", b.hiring_outlook.reason)
        self.assertEqual(b.insights[0].confidence, "Low")

    def test_single_range(self):
        b = brief([ad(1, 100, max_salary=200, salary_string_raw="$100–$200")])
        p = b.statistics.compensation
        self.assertEqual(p.individual_observation, 150)
        self.assertEqual((p.median, p.p25, p.p75, b.recommendations.salary_band), (None,) * 4)
        self.assertNotIn("Median:", markdown(b))

    def test_missing(self):
        p = compensation([ad(1)], None)
        self.assertEqual((p.disclosed_count, p.sample_size, p.disclosure_percentage), (0, 0, 0))
        self.assertIsNone(p.median)

    def test_inclusive_quartiles_and_band(self):
        b = brief([ad(i, i * 10) for i in range(1, 6)])
        p = b.statistics.compensation
        self.assertEqual((p.p25, p.median, p.p75), (20, 30, 40))
        self.assertEqual(b.recommendations.salary_band.minimum, 20)

    def test_currency(self):
        jobs = [ad(1, 100), ad(2, 200), ad(3, 500, currency="EUR")]
        self.assertEqual(compensation(jobs, None).median, 150)
        self.assertEqual(compensation(jobs, "EUR").individual_observation, 500)
        self.assertEqual(compensation(jobs, "INR").sample_size, 0)
        self.assertEqual(compensation(jobs, "INR").disclosed_count, 3)

    def test_period_order_and_no_double_count(self):
        jobs = [ad(1, 50, "hour", min_annual_salary=90000, max_annual_salary=90000),
                ad(2, 8000, "month"), ad(3, 100000)]
        for rows in (jobs, jobs[::-1]):
            p = compensation(rows, None)
            self.assertEqual((p.period, p.p25, p.median, p.p75), ("year", 97000, 98000, 99000))
        self.assertEqual(compensation(jobs[:1], None).individual_observation, 50)
        self.assertEqual(jobs[0].salary_evidence["max_annual_salary"], 90000)

    def test_minimum_only(self):
        p = compensation([ad(1, 100, max_salary=None)], None)
        self.assertEqual((p.disclosed_count, p.sample_size), (1, 0))

    def test_maximum_only(self):
        p = compensation([ad(1, 100, min_salary=None)], None)
        self.assertEqual((p.disclosed_count, p.sample_size), (1, 0))

    def test_invalid(self):
        for x in (-1, 0, 101, float("nan"), float("inf")):
            job = ad(1, x, max_salary=100)
            self.assertIsNone(job.salary)
            self.assertEqual(job.salary_evidence["max_salary"], 100)
            self.assertEqual(compensation([job], None).sample_size, 0)

    def test_concentration(self):
        b = brief([ad(i, 100, company="One firm") for i in range(100)])
        self.assertEqual(b.hiring_outlook.category, "Competitive")
        self.assertIn("Uncertain", b.hiring_outlook.reason)
        self.assertTrue(all(i.confidence == "Low" for i in b.insights))
        self.assertIsNone(b.recommendations.salary_band)

    def test_sparse_dates_and_partial_retrieval(self):
        for b in (brief([ad(i, date_posted=None) for i in range(30)]),
                  brief([ad(i) for i in range(30)], partial=True)):
            self.assertEqual(b.hiring_outlook.category, "Competitive")
            self.assertIn("Tentative", b.hiring_outlook.reason)
            self.assertNotEqual(b.insights[0].confidence, "High")

    def test_independent_confidence(self):
        b = brief([ad(0, 100)] + [ad(i) for i in range(1, 100)])
        self.assertEqual([i.confidence for i in b.insights], ["High", "High", "Low"])
        self.assertIn("1 of 100", b.insights[-1].confidence_reason)

    def test_json_and_markdown(self):
        b = brief([ad(1, 100), ad(2)])
        output = markdown(MarketBrief.model_validate_json(b.model_dump_json()))
        self.assertIn("Individual observation: 100.00 USD/year", output)
        for i in b.insights:
            self.assertIn(i.confidence_reason, output)
            self.assertIn(i.finding, output)

    def test_provenance(self):
        jobs = [ad(1, 100, salary_string_raw="Estimated $100"),
                ad(2, 200, salary_string_raw=None), ad(3, salary_string_raw="$50/hr")]
        p = compensation(jobs, None)
        self.assertEqual((p.disclosed_count, p.predicted_count, p.sample_size), (1, 1, 0))

    def test_low_recent_activity(self):
        b = brief([ad(i, date_posted="2026-11-30") for i in range(20)])
        self.assertEqual(b.hiring_outlook.category, "Favourable")

    def test_older_expansion_cannot_dilute_recent_activity(self):
        jobs = [ad(i, date_posted="2026-10-01") for i in range(90)]
        jobs += [ad(i, date_posted="2026-11-30") for i in range(90, 98)]
        jobs += [ad(98), ad(99)]
        b = brief(jobs, start="2026-09-14")
        self.assertEqual(b.hiring_outlook.category, "Competitive")
        self.assertIn("2/10", b.hiring_outlook.reason)

    def test_legacy_pay(self):
        data = compensation([ad(1, 100)], None).model_dump()
        data["median"] = data.pop("individual_observation")
        self.assertEqual(SalaryStatistics(**data).individual_observation, 100)

    def test_wide_dispersion(self):
        b = brief([ad(i, 100 if i < 20 else 500) for i in range(30)])
        self.assertEqual(b.insights[-1].confidence, "Medium")
        self.assertIsNone(b.recommendations.salary_band)
