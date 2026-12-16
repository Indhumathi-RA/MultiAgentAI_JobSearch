import json
import unittest
from unittest.mock import patch

from agents.coverletter_review_agent import (
    CoverLetterReview,
    CoverLetterReviewAgent,
    CoverLetterReviewError,
)


class CoverLetterReviewAgentTests(unittest.TestCase):
    def test_returns_a_valid_review_and_requests_json(self):
        response_body = {
            "score": 94,
            "missing_skills": [],
            "missing_responsibilities": [],
            "unsupported_claims": [],
            "ats_keyword_coverage": {
                "covered": ["Python", "SQL"],
                "missing": ["monitoring"],
            },
        }
        with patch(
            "agents.coverletter_review_agent.chat",
            return_value={"message": {"content": json.dumps(response_body)}},
        ) as chat:
            review = CoverLetterReviewAgent().review(
                job_description="Build data pipelines",
                cover_letter="Applicant letter",
                resume_text="Python and SQL",
                company="Example Co",
                role="Data Engineer",
                matched_skills=["Python", "SQL"],
                relevant_experience="Built data pipelines",
                responsibilities="Build data pipelines",
            )

        self.assertEqual(review.score, 94)
        self.assertTrue(review.passed)
        self.assertEqual(review.ats_covered, ("Python", "SQL"))
        self.assertEqual(review.ats_missing, ("monitoring",))
        self.assertEqual(chat.call_args.kwargs["format"], "json")
        self.assertEqual(chat.call_args.kwargs["options"], {"temperature": 0.0})
        prompt = chat.call_args.kwargs["messages"][1]["content"]
        self.assertIn("Unsupported claims", prompt)
        self.assertIn("ATS keyword coverage", prompt)
        self.assertIn("generic action verbs", prompt)
        self.assertIn("cannot be reported missing", prompt)
        self.assertIn("clear paraphrases", prompt)
        self.assertIn('"resume": "Python and SQL"', prompt)

    def test_corrects_review_findings_against_source_text(self):
        response_body = {
            "score": 95,
            "missing_skills": ["Python", "AWS"],
            "missing_responsibilities": [
                "designing and maintaining data pipelines using SQL and Python",
                "implementing data quality checks",
            ],
            "unsupported_claims": [
                "I built SQL and Python data pipelines.",
                "I have experience writing data quality tests.",
                "I led a team of 5 engineers.",
            ],
            "ats_keyword_coverage": {"covered": ["SQL"], "missing": []},
        }
        with patch(
            "agents.coverletter_review_agent.chat",
            return_value={"message": {"content": json.dumps(response_body)}},
        ):
            review = CoverLetterReviewAgent().review(
                job_description="Build SQL and Python data pipelines",
                cover_letter=(
                    "I designed and built SQL and Python data pipelines, and added data quality tests."
                ),
                resume_text=(
                    "Built SQL and Python data pipelines. Wrote data quality tests."
                ),
                company="Example Co",
                role="Data Engineer",
                matched_skills=["Python", "SQL", "AWS"],
                relevant_experience="Built SQL and Python data pipelines.",
                responsibilities="Design and maintain data pipelines.",
            )

        self.assertEqual(review.missing_skills, ("AWS",))
        self.assertEqual(review.missing_responsibilities, ())
        self.assertEqual(
            review.unsupported_claims,
            ("I led a team of 5 engineers.",),
        )

    def test_ignores_missing_responsibilities_not_supported_by_resume(self):
        response_body = {
            "score": 92,
            "missing_skills": [],
            "missing_responsibilities": [
                "forecasting monthly net interest income",
                "building SQL data pipelines",
            ],
            "unsupported_claims": [],
            "ats_keyword_coverage": {"covered": [], "missing": []},
        }
        with patch(
            "agents.coverletter_review_agent.chat",
            return_value={"message": {"content": json.dumps(response_body)}},
        ):
            review = CoverLetterReviewAgent().review(
                job_description=(
                    "Forecast monthly net interest income and build SQL data pipelines."
                ),
                cover_letter="I have experience with structured datasets.",
                resume_text="Built and maintained SQL data pipelines.",
                company="Example Co",
                role="Data Engineer",
                matched_skills=["SQL"],
                relevant_experience="Built and maintained SQL data pipelines.",
                responsibilities=(
                    "Forecast monthly net interest income and build SQL data pipelines."
                ),
            )

        self.assertEqual(
            review.missing_responsibilities,
            ("building SQL data pipelines",),
        )

    def test_rejects_invalid_json(self):
        with (
            patch(
                "agents.coverletter_review_agent.chat",
                return_value={"message": {"content": "not json"}},
            ),
            self.assertRaisesRegex(CoverLetterReviewError, "valid JSON"),
        ):
            CoverLetterReviewAgent().review(
                job_description="Job",
                cover_letter="Letter",
                resume_text="Resume",
                company="Example Co",
                role="Engineer",
                matched_skills=[],
                relevant_experience="",
                responsibilities="Job",
            )

    def test_rejects_out_of_range_scores(self):
        result = {
            "score": 101,
            "missing_skills": [],
            "missing_responsibilities": [],
            "unsupported_claims": [],
            "ats_keyword_coverage": {"covered": [], "missing": []},
        }
        with (
            patch(
                "agents.coverletter_review_agent.chat",
                return_value={"message": {"content": json.dumps(result)}},
            ),
            self.assertRaisesRegex(CoverLetterReviewError, "invalid score"),
        ):
            CoverLetterReviewAgent().review(
                job_description="Job",
                cover_letter="Letter",
                resume_text="Resume",
                company="Example Co",
                role="Engineer",
                matched_skills=[],
                relevant_experience="",
                responsibilities="Job",
            )

    def test_fractional_score_below_threshold_does_not_pass(self):
        result = {
            "score": 89.9,
            "missing_skills": [],
            "missing_responsibilities": [],
            "unsupported_claims": [],
            "ats_keyword_coverage": {"covered": [], "missing": []},
        }
        with patch(
            "agents.coverletter_review_agent.chat",
            return_value={"message": {"content": json.dumps(result)}},
        ):
            review = CoverLetterReviewAgent().review(
                job_description="Job",
                cover_letter="Letter",
                resume_text="Resume",
                company="Example Co",
                role="Engineer",
                matched_skills=[],
                relevant_experience="",
                responsibilities="Job",
            )

        self.assertEqual(review.score, 89.9)
        self.assertFalse(review.passed)

    def test_high_score_does_not_override_unsupported_claims(self):
        review = CoverLetterReview(
            score=97,
            missing_skills=(),
            missing_responsibilities=(),
            unsupported_claims=("Unverified employer",),
            ats_covered=(),
            ats_missing=(),
        )

        self.assertFalse(review.passed)


if __name__ == "__main__":
    unittest.main()
