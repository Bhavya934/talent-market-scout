"""Offline geography checks, including real display formats from the saved searches."""
import json
import unittest

from agent.geography import compare, geography
from agent.matching import matches_location
from agent.models import HiringRequest
from agent.tools import normalize
from test_retrieval import execute, request
from test_workflow import response, row


class Geography(unittest.TestCase):
    def test_new_york_scope_from_request(self):
        job = dict(location="Albany, NY")
        plan = dict(location="New York", country_code="us")
        for fields, expected in [({}, "partial"), (dict(city="New York"), "mismatch"),
                                 (dict(region="New York"), "confirmed")]:
            self.assertEqual(geography(plan, job, HiringRequest(**fields), "")[0], expected)

    def test_city_contains_boroughs_and_neighbourhoods(self):
        for place in ("Bronx, NY, US", "East Elmhurst, NY, United States", "Brooklyn, NY",
                      "The Bronx, New York", "Manhattan, NY", "Queens, New York", "Staten Island"):
            with self.subTest(place=place):
                self.assertTrue(matches_location("New York City", "us", place))

    def test_containment_is_directional(self):
        for target, place, expected in [
            ("Queens", "East Elmhurst, NY", "confirmed"),
            ("Bronx", "New York, NY", "partial"),
            ("NYC", "New York State", "partial"),
            ("NYC", "United States", "partial"),
            ("NYC", None, "partial"),
            ("NYC", "New York City Metropolitan Area", "partial"),
            ("NYC", "Remote-FL", "mismatch"),
            ("New York State", "Buffalo, NY", "confirmed"),
            ("NYC", "Manhattan, KS", "mismatch"),
            ("Austin, Texas", "Austin", "partial"),
            ("Portland", "Portland, OR", "partial"),
            ("Portland, OR", "Portland, Maine", "mismatch"),
            ("Texas", "Austin, Texas", "confirmed"),
        ]:
            with self.subTest(target=target, place=place):
                self.assertEqual(compare(target, "us", place), expected)

    def test_aliases_and_qualifiers(self):
        for code, target, label in [
            ("us", "N.Y.C.", "  new   YORK city, NY "), ("us", "New York, NY", "Queens, NY"),
            ("us", "TX", "Austin, Texas"), ("us", "San Francisco", "San Francisco, CA"),
            ("us", "Austin, TX", "Austin, Texas, U.S.A."),
            ("in", "Bangalore", "Bengaluru"), ("in", "Gurgaon", "Gurugram, Haryana"),
            ("in", "Hyderabad, Telangana", "Hyderabad, India"),
            ("in", "Chennai", "Chennai, Tamil Nadu"), ("in", "Mumbai", "Mumbai, Maharashtra"),
            ("gb", "London, UK", "London, England"), ("gb", "London", "London, United Kingdom"),
            ("in", "Delhi NCR", "Delhi NCR"),
        ]:
            with self.subTest(label=label):
                self.assertTrue(matches_location(target, code, label))

    def test_other_markets(self):
        for label in ("Albany, NY", "Buffalo, New York", "Jersey City, NJ", "Newark, New Jersey"):
            with self.subTest(label=label):
                self.assertEqual(compare("New York City", "us", label), "mismatch")
        for code, target, label in [
            ("us", "San Francisco", "San Jose, CA"), ("us", "Austin, Texas", "Austin, MN"),
            ("gb", "London, UK", "London, Ontario"), ("in", "Hyderabad, India", "Hyderabad, Pakistan"),
            ("in", "Bengaluru", "Mumbai"), ("in", "Gurgaon", "New Delhi"),
            ("in", "Delhi", "Delhi NCR"), ("us", "NYC", "Newark, NJ; Buffalo, NY"),
            ("us", "Austin, Texas", "Austin, MN; Dallas, TX"),
        ]:
            with self.subTest(label=label):
                self.assertFalse(matches_location(target, code, label))

    def test_offices(self):
        ny = dict(type="city", name="Queens", admin1_name="New York", country_code="US")
        nj = dict(type="city", name="Newark", admin1_name="New Jersey", country_code="US")
        for label, offices, expected in [
            ("Newark, NJ", [ny], "partial"),
            ("NYC", [nj], "partial"),
            ("Newark, NJ", [nj, ny], "confirmed"),
            ("Newark, NJ", [nj, ny | {"country_code": "CA"}], "mismatch"),
            (None, [ny], "confirmed"),
            ("United States", [ny], "confirmed"),
            ("Atlanta, GA, New York, NY, or Remote, USA", [], "confirmed"),
            ("Virtual / Travel", [], "partial"),
        ]:
            with self.subTest(label=label, offices=offices):
                job = normalize(row(1) | dict(location=label, locations=offices), [])
                if label:
                    self.assertEqual(job.location, label)
                plan = dict(location="NYC", country_code="us")
                self.assertEqual(geography(plan, job.model_dump(), HiringRequest(), "")[0], expected)

    def test_remote_scope(self):
        for target, code, label, restriction, expected in [
            ("India", "in", "Remote anywhere in India", "", "confirmed"),
            ("India", "in", "Remote", "United States only", "mismatch"),
            ("United States", "us", "Remote within the United States", "", "confirmed"),
            ("Texas", "us", "Remote", "", "partial"),
            ("Texas", "us", "Remote within Texas", "", "confirmed"),
            ("Texas", "us", "Remote, TX", "California only", "mismatch"),
            ("Austin, TX", "us", "Austin, Texas", "Remote restricted to Texas", "confirmed"),
            ("NYC", "us", "Buffalo, NY", "Relocation to New York City possible", "mismatch"),
        ]:
            with self.subTest(target=target, label=label):
                plan = dict(location=target, country_code=code)
                job = dict(location=label, work_mode="Remote", country_codes=[code])
                self.assertEqual(geography(plan, job, HiringRequest(work_mode="Remote"), restriction)[0], expected)

    def test_clarification_expansion_and_statistics(self):
        req = request("Software Engineer", "New York City", "us", city="New York City", work_mode="Hybrid")
        ads = [row(i) | dict(location=label, hybrid=True) for i, label in enumerate(
            ("Queens, NY", "New York State", "Albany, NY"), 1)]
        extra = row(4) | dict(location="East Elmhurst, NY", hybrid=True)
        b, bodies, _ = execute(req, [response(*ads), response(extra), response()],
                               "Engineer in Texas", ["Software Engineer in NYC, hybrid instead"], target=3)
        self.assertEqual(len(b.run_notes.clarifications), 1)
        self.assertEqual(b.run_notes.search_expansions, 2)
        for body in bodies:
            self.assertIn("queens", body["job_location_pattern_or"])
            self.assertEqual(body["workplace_types_or"], ["hybrid"])
        self.assertEqual([a.status for a in b.run_notes.assessments],
                         ["confirmed", "partial", "mismatch", "confirmed"])
        self.assertEqual([s.location for s in b.sources], ["Queens, NY", "East Elmhurst, NY"])
        self.assertEqual(b.statistics.compensation.median, 30000)
        self.assertEqual(b.statistics.relevant_count, 2)
        self.assertEqual(b.coverage.partial_matches, 1)

    def test_approved_scope_replaces_prior_city_and_region(self):
        req = request("Software Engineer", "Austin, TX", "us", city="Austin", region="Texas")
        ad = row(1) | dict(location="Bronx, New York", remote=False, hybrid=False)
        edit = json.dumps(dict(location="NYC", work_mode="On-site"))
        b, bodies, _ = execute(req, [response(ad)], answers=[edit], review=True)
        self.assertEqual(b.request.location, "NYC")
        self.assertIsNone(b.request.region)
        self.assertEqual(b.statistics.relevant_count, 1)
        self.assertIn("bronx", bodies[0]["job_location_pattern_or"])

    def test_qualified_city_survives_missing_region_field(self):
        req = request("Software Engineer", "Portland, Oregon", "us", city="Portland")
        wrong = row(1) | dict(location="Portland, Maine")
        right = row(2) | dict(location="Portland, OR")
        b, _, _ = execute(req, [response(wrong), response(right)])
        self.assertEqual([a.plan.location for a in b.run_notes.search_attempts], ["Portland, Oregon"] * 2)
        self.assertEqual([s.location for s in b.sources], ["Portland, OR"])
