import unittest
from unittest.mock import Mock, patch

import numpy as np

from agents.matching_agent import MatchingAgent
from jobs.worker import process_pending_jobs


class FakeEmbeddingModel:
    def __init__(self):
        self.encoded_batches = []

    def encode(self, texts):
        self.encoded_batches.append(texts)
        vectors = {
            "resume": [1.0, 0.0],
            "python role": [1.0, 0.0],
            "design role": [0.0, 1.0],
            "other resume": [0.0, 1.0],
        }
        return np.array([vectors[text] for text in texts])


class MatchingAgentTests(unittest.TestCase):
    def test_batch_matching_reuses_resume_embedding(self):
        model = FakeEmbeddingModel()
        with patch("agents.matching_agent.SentenceTransformer", return_value=model):
            matcher = MatchingAgent()

        scores = matcher.match_many("resume", ["python role", "design role"])
        repeated_score = matcher.match("resume", "python role")
        changed_resume_score = matcher.match("other resume", "python role")

        self.assertEqual(scores, [1.0, 0.0])
        self.assertEqual(repeated_score, 1.0)
        self.assertEqual(changed_resume_score, 0.0)
        self.assertEqual(
            model.encoded_batches,
            [
                ["resume", "python role", "design role"],
                ["python role"],
                ["other resume", "python role"],
            ],
        )

    def test_empty_batch_does_not_encode(self):
        model = FakeEmbeddingModel()
        with patch("agents.matching_agent.SentenceTransformer", return_value=model):
            matcher = MatchingAgent()

        self.assertEqual(matcher.match_many("resume", []), [])
        self.assertEqual(model.encoded_batches, [])


class WorkerBatchMatchingTests(unittest.TestCase):
    def test_worker_batches_claimed_jobs(self):
        matcher = Mock()
        matcher.match_many.return_value = [0.8]
        claimed_job = (1, "Example", "Engineer", "Build software", "https://example.com/job")

        with (
            patch("jobs.worker._read_profile", return_value="resume"),
            patch("jobs.worker._claim_prequalified_jobs", return_value=[]),
            patch("jobs.worker._claim_queued_jobs", return_value=[claimed_job]),
            patch("jobs.worker.get_matcher", return_value=matcher),
            patch("jobs.worker.CoverLetterAgent") as cover_letter_agent,
            patch(
                "jobs.worker._save_match",
                return_value=(False, "Example", "Engineer", claimed_job[4]),
            ) as save_match,
        ):
            cover_letter_agent.return_value.create.return_value = "Cover letter"
            processed = process_pending_jobs()

        self.assertEqual(processed, 1)
        matcher.match_many.assert_called_once_with("resume", ["Build software"])
        cover_letter_agent.return_value.create.assert_called_once_with(
            "resume",
            "Example",
            "Engineer",
            "Build software",
        )
        save_match.assert_called_once_with(1, 0.8, "Cover letter")

    def test_worker_promotes_existing_scores_without_rematching(self):
        prequalified_job = (
            1,
            "Example",
            "AI Engineer",
            "Machine learning",
            "https://example.com/job",
            0.5,
        )
        with (
            patch("jobs.worker._read_profile", return_value="resume"),
            patch("jobs.worker._claim_prequalified_jobs", return_value=[prequalified_job]),
            patch("jobs.worker._claim_queued_jobs", return_value=[]),
            patch("jobs.worker.get_matcher") as get_matcher,
            patch("jobs.worker.CoverLetterAgent") as cover_letter_agent,
            patch(
                "jobs.worker._save_match",
                return_value=(False, "Example", "AI Engineer", prequalified_job[4]),
            ) as save_match,
        ):
            cover_letter_agent.return_value.create.return_value = "Cover letter"
            processed = process_pending_jobs()

        self.assertEqual(processed, 1)
        get_matcher.assert_not_called()
        cover_letter_agent.return_value.create.assert_called_once_with(
            "resume",
            "Example",
            "AI Engineer",
            "Machine learning",
        )
        save_match.assert_called_once_with(1, 0.5, "Cover letter")

    def test_worker_does_not_load_matcher_when_queue_is_empty(self):
        with (
            patch("jobs.worker._read_profile", return_value="resume"),
            patch("jobs.worker._claim_prequalified_jobs", return_value=[]),
            patch("jobs.worker._claim_queued_jobs", return_value=[]),
            patch("jobs.worker.get_matcher") as get_matcher,
        ):
            processed = process_pending_jobs()

        self.assertEqual(processed, 0)
        get_matcher.assert_not_called()


if __name__ == "__main__":
    unittest.main()
