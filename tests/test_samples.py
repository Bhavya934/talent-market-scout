"""Offline checks against the evidence actually shipped with each sample."""
import json
import unittest
from pathlib import Path

from agent.models import MarketBrief, PostingEvidence
from agent.matching import matches_location
from agent.report import measure
from run_cli import markdown


class SampleTests(unittest.TestCase):
    def test_locations(self):
        self.assertTrue(matches_location("Texas", "us", "Austin, TX"))
        self.assertFalse(matches_location("Texas", "us", "Costa Mesa, California"))
        self.assertTrue(matches_location("Bangalore", "in", "Bengaluru, Karnataka"))
        self.assertFalse(matches_location("Bangalore", "in", "Mumbai"))
        self.assertFalse(matches_location("Paris", "fr", None))

    def test_rebuild_samples(self):
        for name in ("clear", "ambiguous"):
            with self.subTest(sample=name):
                folder = Path(__file__).resolve().parents[1] / "samples" / (name + "_run")
                brief = MarketBrief.model_validate_json((folder / "brief.json").read_bytes())
                self.assertEqual(markdown(brief), (folder / "brief.md").read_text(encoding="utf8"))
                notes = brief.run_notes
                self.assertEqual(bool(notes.clarifications), name == "ambiguous")
                self.assertEqual(notes.model_dump()["clarifications"],
                                 json.loads((folder / "clarifications.json").read_bytes()))
                stats = brief.statistics
                plan = notes.search_attempts[0].plan
                evidence = {}
                for src in brief.sources:
                    self.assertTrue(matches_location(plan.location, plan.country_code, src.location))
                    self.assertTrue(src.source_url)
                    evidence[src.posting_id] = PostingEvidence(
                        posting_id=src.posting_id, is_relevant=True,
                        skills=src.skill_mentions, evidence_snippets=src.skill_mentions)
                actual = measure(brief.sources, evidence, plan.end_date.isoformat(),
                                 brief.request.currency, sum(a.retrieved_count for a in notes.search_attempts),
                                 stats.unique_count, notes.duplicates_removed, stats.usable_descriptions)
                self.assertEqual(stats, actual)
                self.assertEqual(brief.status, "completed")
