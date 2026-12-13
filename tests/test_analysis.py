import unittest

from pydantic import ValidationError

from agent.models import BatchAnalysis, MarketStatistics


AD = dict(posting_id="a", is_relevant=True, skills=["JS", "JavaScript", "AWS", "aws"],
          evidence_snippets=["JS and AWS"])
PAY = dict(sample_size=2, supporting_posting_ids=["a", "b"], disclosed_count=2,
           predicted_count=1, disclosure_percentage=66.67, currency="INR", period="year",
           p25=100, median=150, p75=200)
SKILL = dict(name="JavaScript", posting_ids=["a"], count=1, percentage=33.33)
STATS = dict(retrieved_count=4, duplicates_removed=1, unique_count=3, relevant_count=3,
             analyzed_posting_ids=["a", "b", "c"], recency_days=30, recent_count=2,
             known_posting_dates=2, usable_descriptions=3, top_employers=[],
             skills=[SKILL], compensation=PAY)


class AnalysisTests(unittest.TestCase):
    def test_verify_and_merge(self):
        batch = BatchAnalysis(postings=[AD])
        batch.verify_against({"a": "Requires JS and AWS."})
        merged = BatchAnalysis.merge([batch, batch])
        self.assertEqual(list(merged), ["a"])
        self.assertEqual(merged["a"].skills, ["JavaScript", "AWS"])
        for texts in [{"a": "Python"}, {"b": "JS and AWS"}, {"a": "JS and AWS", "b": ""}]:
            with self.assertRaises(ValueError):
                batch.verify_against(texts)
        with self.assertRaises(ValueError):
            BatchAnalysis.merge([batch, BatchAnalysis(postings=[AD | dict(is_relevant=False)])])

    def test_invalid_batches(self):
        for ads in [[AD, AD], [AD | dict(evidence_snippets=[])],
                    [AD | dict(posting_id=str(i)) for i in range(201)]]:
            with self.assertRaises(ValidationError):
                BatchAnalysis(postings=ads)

    def test_round_trip(self):
        stats = MarketStatistics(**STATS)
        self.assertEqual(MarketStatistics.model_validate_json(stats.model_dump_json()), stats)

    def test_invalid_statistics(self):
        for change in [dict(recent_count=3), dict(relevant_count=-1),
                       dict(analyzed_posting_ids=["a", "a", "c"]),
                       dict(skills=[SKILL | dict(percentage=45)]),
                       dict(skills=[SKILL | dict(count=2)]),
                       dict(skills=[SKILL | dict(posting_ids=["unknown"])])]:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                MarketStatistics(**(STATS | change))
        for change in [dict(p25=151), dict(p75=None), dict(disclosure_percentage=101),
                       dict(predicted_count=2), dict(supporting_posting_ids=["a", "a"])]:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                MarketStatistics(**(STATS | dict(compensation=PAY | change)))

    def test_empty_market(self):
        pay = dict(sample_size=0, supporting_posting_ids=[], disclosed_count=0,
                   predicted_count=0, disclosure_percentage=None)
        empty = dict(retrieved_count=0, duplicates_removed=0, unique_count=0, relevant_count=0,
                     analyzed_posting_ids=[], recency_days=30, recent_count=0,
                     known_posting_dates=0, usable_descriptions=0, top_employers=[], skills=[])
        self.assertIsNone(MarketStatistics(**empty, compensation=pay).compensation.median)
        for change in [dict(median=100), dict(disclosure_percentage=0)]:
            with self.assertRaises(ValidationError):
                MarketStatistics(**empty, compensation=pay | change)
