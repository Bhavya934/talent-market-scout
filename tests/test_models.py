import unittest

from pydantic import ValidationError

from agent.models import ClarificationDecision, HiringRequest


class RequestTests(unittest.TestCase):
    def test_clear_request(self):
        decision = ClarificationDecision.model_validate_json(
            '{"request":{"role":" Data Analyst ","location":"Bangalore"},'
            '"needs_clarification":false,"questions":[]}'
        )
        self.assertEqual(decision.request.model_dump(exclude_none=True),
                         {"role": "Data Analyst", "location": "Bangalore"})

    def test_ambiguous_or_incomplete(self):
        for request in ({"role": "Engineer", "location": "Texas"}, {}):
            decision = ClarificationDecision(
                request=request, needs_clarification=True, questions=["Which discipline?"]
            )
            self.assertTrue(decision.needs_clarification)

    def test_invalid_routing(self):
        ready = {"role": "Data Analyst", "location": "Bangalore"}
        for request, needs, questions in [
            (ready, True, []), (ready, False, ["Why?"]),
            (ready, True, ["A?", "B?", "C?", "D?"]),
            (ready, True, [" "]), (ready, True, ["Where?", " where? "]),
            ({"role": "Analyst"}, False, []), ({"location": "Texas"}, False, []),
        ]:
            with self.subTest(request=request, questions=questions), self.assertRaises(ValidationError):
                ClarificationDecision(request=request, needs_clarification=needs, questions=questions)

    def test_invalid_preferences(self):
        for fields in ({"role": " "}, {"currency": "inr"}, {"work_mode": "Sometimes"}):
            with self.subTest(fields=fields), self.assertRaises(ValidationError):
                HiringRequest(**fields)
